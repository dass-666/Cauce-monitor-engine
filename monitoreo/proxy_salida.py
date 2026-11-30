"""E13 · Proxy de salida del conector: la ÚNICA puerta a internet de Forms aislado (docs: ARQUITECTURA_RED_FORMS.md).

Lo ejecuta Monitor (su cuenta sí tiene red). La cuenta del conector no tiene salida directa (cortafuegos) y solo puede
llegar a este proxy en 127.0.0.1. Reglas, todas obligatorias:

- **Autenticación por sesión:** cada lanzamiento de Forms recibe una credencial temporal (`Proxy-Authorization: Basic`,
  usuario `cauce`, clave aleatoria de 32 bytes). Sin ella, o con una revocada o caducada: 407. Revocar una sesión corta
  sus túneles abiertos.
- **Solo `CONNECT host:443`** (HTTPS de extremo a extremo; el proxy no descifra nada). Cualquier otro método o puerto: 403.
- **Solo dominios autorizados** (igual o subdominio de una entrada de la lista). Nunca IP literales.
- **Sin redes privadas ni servicios locales:** el proxy resuelve el DNS él mismo y rechaza el destino si ALGUNA dirección
  resuelta es loopback, privada, enlace local, CGNAT/Tailscale, multicast, reservada o sin especificar. Después se conecta
  a la dirección ya comprobada (no vuelve a resolver): un cambio malicioso de DNS entre la comprobación y la conexión
  (DNS rebinding) no sirve.
- **Registro sin contenido:** fecha, sesión (huella), destino, resultado y bytes. Nunca cabeceras ni datos.
- **Lectura pública (E15):** la misma regla que Monitor aplica a sus análisis. Forms puede pedir, con su credencial,
  `GET http://cauce-lectura.invalid/comprobar?url=https://…&conceder=1`: Monitor comprueba (con su red) que la página es
  https y que su robots.txt admite la lectura automática; si `conceder=1` y se admite, ESA sesión puede abrir túneles a
  ese host durante `LECTURA_S` segundos (solo para analizar: Forms no rellena ni envía en una página no registrada).
  Las demás reglas (puerto 443, sin IP literales, sin destinos privados) se aplican igual.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import secrets
import select
import socket
import socketserver
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable
from urllib.parse import parse_qs, urlsplit

PUERTO_DESTINO = 443
_NO_PUBLICAS = [ipaddress.ip_network(n) for n in ("100.64.0.0/10", "192.0.0.0/24", "198.18.0.0/15", "64:ff9b::/96")]


def direccion_publica(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return False
    if a.version == 6 and a.ipv4_mapped:
        a = a.ipv4_mapped
    if (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified
            or not a.is_global):
        return False
    return not any(a in n for n in _NO_PUBLICAS if n.version == a.version)


def es_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def resolver_sistema(host: str, puerto: int) -> list[str]:
    return sorted({i[4][0] for i in socket.getaddrinfo(host, puerto, type=socket.SOCK_STREAM)})


@dataclass
class Sesion:
    clave: str
    caduca: float
    revocada: bool = False
    tuneles: set = field(default_factory=set)
    lecturas: dict = field(default_factory=dict)      # host → hasta cuándo (lectura pública concedida)


MAX_EVENTOS = 500
LECTURA_HOST = "cauce-lectura.invalid"                 # nombre reservado (.invalid): nunca sale a la red
LECTURA_S = 300.0
_HOST = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*\.?$")

class ProxySalida:
    def __init__(self, dominios: Iterable[str], *, puerto: int = 0, registro: Path | None = None,
                 resolver: Callable[[str, int], list[str]] = resolver_sistema,
                 es_publica: Callable[[str], bool] = direccion_publica, conectar=None, plazo_s: float = 15.0,
                 comprobar_lectura: Callable[[str], tuple[bool, str]] | None = None):
        self.dominios = {d.strip().lower().rstrip(".") for d in dominios if d and d.strip()}
        self._comprobar_lectura = comprobar_lectura
        self._resolver, self._publica, self._plazo = resolver, es_publica, plazo_s
        self._conectar = conectar or (lambda ip, p: socket.create_connection((ip, p), timeout=plazo_s))
        self._sesiones: dict[str, Sesion] = {}
        self._lock = threading.Lock()
        self.registro = registro
        self.eventos: list[dict] = []
        yo = self

        class H(socketserver.BaseRequestHandler):
            def handle(self):
                yo._atender(self.request)

        class S(socketserver.ThreadingTCPServer):
            daemon_threads = True
            allow_reuse_address = False

        self._srv = S(("127.0.0.1", puerto), H)
        self.puerto = self._srv.server_address[1]
        self._hilo: threading.Thread | None = None

    # -------------------------------------------------------------------------------- sesiones
    def nueva_sesion(self, duracion_s: float = 3600) -> tuple[str, str]:
        """(id, clave) para UN lanzamiento de Forms. La clave solo se entrega a ese proceso (stdin/entorno propio)."""
        sid, clave = "s" + secrets.token_hex(6), secrets.token_urlsafe(32)
        with self._lock:
            self._sesiones[sid] = Sesion(clave, time.time() + duracion_s)
        return sid, clave

    def revocar(self, sid: str) -> int:
        """Revoca la credencial y corta sus túneles. Devuelve cuántos túneles cerró."""
        with self._lock:
            s = self._sesiones.get(sid)
            if not s:
                return 0
            s.revocada = True
            tun = list(s.tuneles)
        for c in tun:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()
        return len(tun)

    def _autenticar(self, cabeceras: dict) -> Sesion | None:
        v = cabeceras.get("proxy-authorization", "")
        if not v.lower().startswith("basic "):
            return None
        try:
            usuario, _, clave = base64.b64decode(v[6:].strip()).decode("utf-8").partition(":")
        except (ValueError, UnicodeDecodeError):
            return None
        if usuario != "cauce":
            return None
        ahora = time.time()
        with self._lock:
            for s in self._sesiones.values():
                if hmac.compare_digest(s.clave, clave):
                    return s if not s.revocada and s.caduca > ahora else None
        return None

    # -------------------------------------------------------------------------------- reglas
    def autorizado(self, host: str) -> bool:
        h = host.lower().rstrip(".")
        return any(h == d or h.endswith("." + d) for d in self.dominios)

    @staticmethod
    def _lectura_vigente(s: Sesion | None, host: str) -> bool:
        return bool(s) and s.lecturas.get(host.lower().rstrip("."), 0) > time.time()

    def _decidir(self, metodo: str, destino: str, sesion: Sesion | None = None) -> tuple[int, str, str | None]:
        """(código, motivo, ip elegida)."""
        if metodo != "CONNECT":
            return 403, "METODO_NO_PERMITIDO", None
        host, _, puerto = destino.rpartition(":")
        host = host.strip("[]")
        if not host or puerto != str(PUERTO_DESTINO):
            return 403, "PUERTO_NO_PERMITIDO", None
        if es_ip_literal(host):
            return 403, "IP_LITERAL", None
        if not _HOST.match(host.lower()):
            return 403, "HOST_NO_VALIDO", None      # etiquetas vacías o de más de 63: el resolvedor lanzaba UnicodeError
        if not self.autorizado(host) and not self._lectura_vigente(sesion, host):
            return 403, "DOMINIO_NO_AUTORIZADO", None
        try:
            ips = self._resolver(host, PUERTO_DESTINO)
        except (OSError, UnicodeError, ValueError):
            return 502, "DNS_SIN_RESPUESTA", None
        if not ips:
            return 502, "DNS_SIN_RESPUESTA", None
        if any(not self._publica(ip) for ip in ips):
            return 403, "DESTINO_PRIVADO_O_LOCAL", None
        return 200, "PERMITIDO", ips[0]

    # -------------------------------------------------------------------------------- conexión
    def _anotar(self, **ev):
        ev = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), **ev}
        self.eventos.append(ev)
        if len(self.eventos) > MAX_EVENTOS:           # el proxy puede vivir horas: la copia en memoria no crece sin fin
            del self.eventos[:len(self.eventos) - MAX_EVENTOS]
        if self.registro:
            with open(self.registro, "a", encoding="utf-8") as f:
                f.write(json.dumps(ev, ensure_ascii=False) + "\n")

    def _atender(self, c: socket.socket):
        c.settimeout(self._plazo)
        datos = b""
        try:
            while b"\r\n\r\n" not in datos and len(datos) < 8192:
                b = c.recv(4096)
                if not b:
                    return
                datos += b
        except OSError:
            return
        lineas = datos.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
        try:
            metodo, destino, _ = lineas[0].split(" ", 2)
        except ValueError:
            return self._responder(c, 400, "PETICION_INVALIDA")
        cab = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lineas[1:])}
        s = self._autenticar(cab)
        if s is None:
            self._anotar(sesion=None, destino=destino[:200], resultado="407")
            return self._responder(c, 407, "AUTENTICACION_REQUERIDA",
                                   extra=b"Proxy-Authenticate: Basic realm=\"cauce\"\r\n")
        huella = hashlib.sha256(s.clave.encode()).hexdigest()[:10]
        if metodo == "GET" and urlsplit(destino).hostname == LECTURA_HOST:
            return self._lectura(c, s, destino, huella)
        codigo, motivo, ip = self._decidir(metodo, destino, s)
        if codigo != 200:
            self._anotar(sesion=huella, destino=destino[:200], resultado=f"{codigo} {motivo}")
            return self._responder(c, codigo, motivo)
        try:
            r = self._conectar(ip, PUERTO_DESTINO)
        except OSError:
            self._anotar(sesion=huella, destino=destino[:200], resultado="502 SIN_CONEXION")
            return self._responder(c, 502, "SIN_CONEXION")
        with self._lock:
            s.tuneles.add(c)
        c.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        enviados = recibidos = 0
        try:
            r.settimeout(None)
            c.settimeout(None)
            while True:
                listos, _, _ = select.select([c, r], [], [], 30)
                if not listos or s.revocada:
                    break
                for a in listos:
                    b = a.recv(65536)
                    if not b:
                        raise ConnectionError
                    (r if a is c else c).sendall(b)
                    if a is c:
                        enviados += len(b)
                    else:
                        recibidos += len(b)
        except (OSError, ConnectionError, ValueError):
            pass
        finally:
            with self._lock:
                s.tuneles.discard(c)
            for x in (r, c):
                try:
                    x.close()
                except OSError:
                    pass
            self._anotar(sesion=huella, destino=destino[:200], resultado="200 TUNEL", enviados=enviados, recibidos=recibidos)

    def _lectura(self, c, s: Sesion, destino: str, huella: str):
        """Comprobación de lectura pública (robots.txt) y, si se pide, permiso temporal de túnel para ESA sesión."""
        u = urlsplit(destino)
        q = parse_qs(u.query)
        url = (q.get("url") or [""])[0][:500]
        conceder = (q.get("conceder") or ["0"])[0] == "1"
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
        if u.path != "/comprobar" or not url:
            admite, motivo = False, "petición no válida"
        elif self._comprobar_lectura is None:
            admite, motivo = False, "este puesto no admite la lectura pública"
        elif urlsplit(url).scheme != "https" or not host or es_ip_literal(host) or not _HOST.match(host):
            admite, motivo = False, "un sitio externo debe ser https://dominio/… (sin IP)"
        elif self.autorizado(host):
            admite, motivo = True, "dominio registrado"
        else:
            try:
                admite, motivo = self._comprobar_lectura(url)
            except Exception:  # noqa: BLE001 - si no se puede saber, no
                admite, motivo = False, "no se pudo comprobar si el sitio admite lectura automática (robots.txt)"
        if admite and conceder and not self.autorizado(host):
            with self._lock:
                s.lecturas[host] = time.time() + LECTURA_S
        self._anotar(sesion=huella, destino=f"lectura {host}"[:200],
                     resultado=("200 LECTURA_CONCEDIDA" if admite and conceder else "200 LECTURA_ADMITIDA") if admite
                     else "403 LECTURA_NO_ADMITIDA")
        cuerpo = json.dumps({"admite": bool(admite), "motivo": motivo, "registrado": self.autorizado(host) if host else False},
                            ensure_ascii=False).encode("utf-8")
        try:
            c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n"
                      + f"Content-Length: {len(cuerpo)}\r\nConnection: close\r\n\r\n".encode() + cuerpo)
        except OSError:
            pass
        finally:
            c.close()

    @staticmethod
    def _responder(c, codigo, motivo, extra=b""):
        try:
            c.sendall(f"HTTP/1.1 {codigo} {motivo}\r\n".encode() + extra + b"Content-Length: 0\r\nConnection: close\r\n\r\n")
        except OSError:
            pass
        finally:
            c.close()

    def iniciar(self) -> "ProxySalida":
        self._hilo = threading.Thread(target=self._srv.serve_forever, daemon=True, name="proxy-salida")
        self._hilo.start()
        return self

    def detener(self):
        self._srv.shutdown()
        self._srv.server_close()
        with self._lock:
            sids = list(self._sesiones)
        for sid in sids:
            self.revocar(sid)
