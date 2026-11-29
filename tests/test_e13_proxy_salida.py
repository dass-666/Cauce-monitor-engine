"""E13 · Proxy de salida del conector: autenticación, solo dominios autorizados, nada privado o local, DNS fijado,
cierre y revocación. Sin internet: el «destino» es un servidor de eco local y la resolución DNS se simula."""
from __future__ import annotations

import base64
import socket
import socketserver
import threading
import time

import pytest

from monitoreo.proxy_salida import ProxySalida, direccion_publica


class Eco(socketserver.BaseRequestHandler):
    def handle(self):
        while True:
            b = self.request.recv(4096)
            if not b:
                return
            self.request.sendall(b"ECO:" + b)


@pytest.fixture
def eco():
    s = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Eco)
    s.daemon_threads = True
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield s.server_address[1]
    s.shutdown()
    s.server_close()


DNS = {"portal.autorizado.test": ["93.184.216.10"], "www.portal.autorizado.test": ["93.184.216.11"],
       "otro.test": ["93.184.216.20"], "rebind.autorizado.test": ["93.184.216.12", "127.0.0.1"],
       "interno.autorizado.test": ["192.168.1.50"], "ts.autorizado.test": ["100.100.24.25"]}


@pytest.fixture
def proxy(eco):
    conexiones = []

    def conectar(ip, puerto):            # el «internet»: cualquier IP pública comprobada acaba en el eco local
        conexiones.append(ip)
        return socket.create_connection(("127.0.0.1", eco), timeout=5)

    p = ProxySalida(["autorizado.test"], resolver=lambda h, _p: DNS[h], conectar=conectar).iniciar()
    p.conexiones = conexiones
    yield p
    p.detener()


def pedir(p, destino, clave=None, metodo="CONNECT"):
    s = socket.create_connection(("127.0.0.1", p.puerto), timeout=5)
    cab = f"{metodo} {destino} HTTP/1.1\r\nHost: {destino}\r\n"
    if clave is not None:
        cab += "Proxy-Authorization: Basic " + base64.b64encode(f"cauce:{clave}".encode()).decode() + "\r\n"
    s.sendall((cab + "\r\n").encode())
    linea = s.recv(4096).split(b"\r\n", 1)[0].decode()
    return s, int(linea.split(" ")[1])


def test_sin_credencial_o_con_una_falsa_407(proxy):
    assert pedir(proxy, "portal.autorizado.test:443")[1] == 407
    assert pedir(proxy, "portal.autorizado.test:443", "inventada")[1] == 407
    assert proxy.conexiones == []


def test_dominio_autorizado_tunel_y_solo_a_la_ip_comprobada(proxy):
    _, clave = proxy.nueva_sesion()
    s, cod = pedir(proxy, "www.portal.autorizado.test:443", clave)
    assert cod == 200
    s.sendall(b"hola")
    assert s.recv(100) == b"ECO:hola"
    assert proxy.conexiones == ["93.184.216.11"]


@pytest.mark.parametrize("destino,codigo", [
    ("otro.test:443", 403),                    # dominio no autorizado
    ("autorizado.test.evil.test:443", 403),     # parecido no es subdominio
    ("portal.autorizado.test:80", 403),         # solo 443
    ("portal.autorizado.test:22", 403),
    ("93.184.216.10:443", 403),                 # IP literal
    ("[::1]:443", 403),
    ("127.0.0.1:443", 403),
    ("rebind.autorizado.test:443", 403),        # alguna IP resuelta es local: no se conecta a ninguna
    ("interno.autorizado.test:443", 403),       # red privada
    ("ts.autorizado.test:443", 403),            # CGNAT / Tailscale
])
def test_denegados(proxy, destino, codigo):
    _, clave = proxy.nueva_sesion()
    assert pedir(proxy, destino, clave)[1] == codigo
    assert proxy.conexiones == []


def test_otros_metodos_no(proxy):
    _, clave = proxy.nueva_sesion()
    assert pedir(proxy, "http://portal.autorizado.test/", clave, metodo="GET")[1] == 403


def test_revocar_corta_el_tunel_y_la_credencial(proxy):
    sid, clave = proxy.nueva_sesion()
    s, cod = pedir(proxy, "portal.autorizado.test:443", clave)
    assert cod == 200
    assert proxy.revocar(sid) == 1
    time.sleep(0.3)
    s.settimeout(3)
    try:
        cerrado = s.recv(10) == b""
    except OSError:
        cerrado = True
    assert cerrado
    assert pedir(proxy, "portal.autorizado.test:443", clave)[1] == 407


def test_credencial_caducada(proxy):
    _, clave = proxy.nueva_sesion(duracion_s=0.2)
    time.sleep(0.4)
    assert pedir(proxy, "portal.autorizado.test:443", clave)[1] == 407


def test_registro_sin_contenido(proxy):
    _, clave = proxy.nueva_sesion()
    s, _ = pedir(proxy, "portal.autorizado.test:443", clave)
    s.sendall(b"DATO-PRIVADO-ZZ")
    s.recv(100)
    s.close()
    time.sleep(0.5)
    texto = repr(proxy.eventos)
    assert "DATO-PRIVADO-ZZ" not in texto and clave not in texto and "portal.autorizado.test:443" in texto


@pytest.mark.parametrize("ip,publica", [("8.8.8.8", True), ("127.0.0.1", False), ("10.1.2.3", False), ("192.168.0.1", False),
                                        ("169.254.1.1", False), ("100.64.0.1", False), ("::1", False), ("fe80::1", False),
                                        ("::ffff:127.0.0.1", False), ("0.0.0.0", False), ("224.0.0.1", False)])
def test_clasificacion_de_direcciones(ip, publica):
    assert direccion_publica(ip) is publica


@pytest.mark.parametrize("host", ["a" * 70 + ".permitido.example", "a..permitido.example", "-x.permitido.example",
                                  "permitido.example..", "esp acio.permitido.example"])
def test_e14_nombre_de_host_mal_formado_se_rechaza_con_respuesta_y_registro(host):
    """Revisión de seguridad E14: una etiqueta de más de 63 caracteres o vacía hacía lanzar UnicodeError al resolvedor;
    el hilo moría sin responder y sin dejar registro. Ahora: 403 HOST_NO_VALIDO y evento."""
    def resolver(h, p):
        raise UnicodeError("label too long")
    px = ProxySalida(["permitido.example"], resolver=resolver)
    assert px._decidir("CONNECT", f"{host}:443")[:2] == (403, "HOST_NO_VALIDO")
    assert px._decidir("CONNECT", "www.permitido.example:443")[:2] == (502, "DNS_SIN_RESPUESTA")   # ya no tumba el hilo
