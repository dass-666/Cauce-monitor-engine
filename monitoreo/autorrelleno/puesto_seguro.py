"""E14 · Puesto Forms AISLADO: la puerta de seguridad conectada al lanzamiento operativo de Forms.

Hasta E13 la puerta (`conector.aislamiento.puede_lanzar`) existía y estaba firmada, pero Forms lo seguía arrancando el
laboratorio con el mismo usuario de Windows que Monitor. Aquí es Monitor quien arranca el puesto Forms, y solo así:

1. **Puerta**: `puede_lanzar()` en el momento del arranque: resultado A1–A11 firmado por una persona y vigente, la
   cuenta configurada es la firmada, y la sonda ejecutada COMO esa cuenta ahora mismo da DENEGADO en todo lo privado.
   Si falla, no se arranca nada y queda el motivo (sin rutas ni datos).
2. **Sin restos ni duplicados**: no hay otra instancia (puerto de Forms libre, ningún autorrellenado en curso); los
   procesos que quedaran de la cuenta se terminan antes (la cuenta es solo del conector).
3. **Proxy de salida**: se arranca el proxy de Monitor (solo 127.0.0.1, solo CONNECT :443 a los dominios autorizados)
   y se crea UNA credencial temporal para esta sesión del puesto. Si el proxy no arranca, no se lanza Forms.
4. **Lanzamiento como la cuenta restringida** (CreateProcessWithLogonW + Job Object): entorno limpio (ni una variable
   MONITOREO_*), perfil apuntando a su carpeta de trabajo, la credencial del proxy solo en SU entorno.
5. **Identidad en marcha**: el proceso que escucha en el puerto de Forms debe ser de la cuenta restringida; si no lo es
   (otro programa ocupó el puerto, o Forms corre con otro usuario) se cancela todo.
6. **Cierre**: al detener, al vencer el plazo, al morir Forms o al apagar Monitor se termina el árbol de procesos (Job),
   se REVOCA la credencial (corta los túneles abiertos), se detiene el proxy y se comprueba que no queda ningún
   proceso de la cuenta. Si Monitor muere de golpe, Windows cierra el Job (mata Forms y Chromium) y el proxy muere con
   Monitor; al volver a arrancar, `al_arrancar()` limpia lo que quedara.
7. **Vigilancia**: mientras el puesto está activo se vuelve a comprobar cada minuto que el resultado firmado sigue
   siendo válido (firma íntegra, no vencido, misma cuenta). Si deja de valer, se cierra el puesto.

Con el modo exigido (`MONITOREO_PUESTO_SEGURO=1`), `puesto_forms.preparar` se niega a enviar un expediente si el puesto
aislado no está ACTIVO: los datos no salen de Monitor hacia un Forms que no se lanzó por esta puerta.

Límites (no afirmar lo contrario):
- Sigue siendo SOLO laboratorio (`entorno.lab_enabled()`); esto no habilita datos reales, que además exigen la
  autorización institucional y el resto de condiciones del piloto.
- La sonda no se repite mientras el puesto está activo (termina los procesos de la cuenta): un cambio de permisos
  hecho CON el puesto abierto se detecta en el siguiente arranque, no al instante.
- No cubre a un administrador del equipo ni a SYSTEM (igual que la especificación de aislamiento).
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import socket
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import entorno, security
from ..conector import aislamiento as ais
from . import aislamiento_lab as al

log = logging.getLogger("monitoreo.puesto_seguro")

VARIABLE = "MONITOREO_PUESTO_SEGURO"                    # «1»: los expedientes solo viajan a un puesto aislado activo
VARIABLE_PUERTO = "MONITOREO_PUESTO_SEGURO_PUERTO"      # puerto local de la interfaz de Forms
VARIABLE_ENV = "MONITOREO_PUESTO_SEGURO_ENV"            # archivo JSON con el entorno propio de Forms (CAUCE_*, PLAYWRIGHT_*)
VARIABLE_HORAS = "MONITOREO_PUESTO_SEGURO_HORAS"        # duración máxima de una sesión del puesto (por defecto 12 h)
VARIABLE_PROXY_PUERTO = "MONITOREO_PROXY_PUERTO"        # puerto del proxy de salida (por defecto 9399)
VARIABLE_PROXY_DOMINIOS = "MONITOREO_PROXY_DOMINIOS"    # archivo JSON con la lista de dominios externos autorizados
VARIABLE_PROXY_REGISTRO = "MONITOREO_PROXY_REGISTRO"    # archivo .jsonl del proxy (sin contenido ni credenciales)

DETENIDO, COMPROBANDO, ARRANCANDO, ACTIVO, DETENIENDO = "DETENIDO", "COMPROBANDO", "ARRANCANDO", "ACTIVO", "DETENIENDO"
PREFIJOS_ENV = ("CAUCE_", "PLAYWRIGHT_")                # lo único que se acepta del archivo de entorno de Forms
PROHIBIDAS_ENV = ("CAUCE_PROXY_URL", "CAUCE_PROXY_CLAVE", "CAUCE_FORMS_AUTOMATICA",   # las pone (o no) Monitor
                  "CAUCE_MONITOR_SECRETO", "CAUCE_MONITOR_SECRETO_FILE", "CAUCE_FORMS_SESION",
                  "CAUCE_NE_SESSION_TOKEN_FILE")         # E17b: la credencial del motor solo la entrega Monitor
ESPERA_PUERTO_S = 90.0
PERIODO_VIGILANCIA_S = 60.0

_LOCK = threading.RLock()


class Negado(Exception):
    def __init__(self, codigo: str, mensaje: str, status: int = 409):
        super().__init__(mensaje)
        self.codigo, self.mensaje, self.status = codigo, mensaje, status


class _Estado:
    def __init__(self):
        self.estado = DETENIDO
        self.desde: datetime | None = None
        self.comprobado_en: datetime | None = None
        self.motivo_puerta: str | None = None        # texto de puede_lanzar() del último intento
        self.ultimo_fin: dict | None = None          # cómo terminó la última sesión (sin datos)
        self.usuario: str | None = None
        self.puerto: int | None = None
        self.proxy = None
        self.sid: str | None = None
        self.lanzador = None
        self.hilo: threading.Thread | None = None
        self.parar = threading.Event()
        self.motivo_parada: str | None = None
        self.secreto: str | None = None              # secreto Monitor↔Forms de ESTA sesión (nunca sale en el estado)
        self.sesion: str | None = None               # testigo de la interfaz de Forms de ESTA sesión (ver url_interfaz)
        self.red: dict | None = None                 # E17b: credencial de Network Engine del puesto (sin el secreto)


_E = _Estado()

# Puntos de sustitución para las pruebas (en la máquina real son los de verdad).
_puede_lanzar = ais.puede_lanzar
_fabrica = al.fabrica
_limpiar = al.limpiar_huerfanos


def _proxy_nuevo(dominios, puerto, registro):
    from ..planificador.fuentes_web import comprobar_lectura_publica
    from ..proxy_salida import ProxySalida
    # E15: Forms analiza una página pública no registrada con la MISMA regla que Monitor (robots.txt), pidiéndola aquí
    return ProxySalida(dominios, puerto=puerto, registro=registro, comprobar_lectura=comprobar_lectura_publica)


# ------------------------------------------------------------------------------------------- configuración
def exigido(env: dict | None = None) -> bool:
    return ((os.environ if env is None else env).get(VARIABLE) or "").strip() == "1"


def _entero(env: dict, nombre: str, defecto: int) -> int:
    try:
        v = int((env.get(nombre) or "").strip() or defecto)
    except ValueError:
        v = defecto
    return v


def puerto_forms(env: dict | None = None) -> int | None:
    v = _entero(os.environ if env is None else env, VARIABLE_PUERTO, 0)
    return v if 1024 <= v <= 65535 else None


def _leer_json(ruta: str, tipo):
    try:
        d = json.loads(Path(ruta).read_text("utf-8-sig"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, tipo) else None


def dominios(env: dict) -> list[str]:
    """Dominios externos que el proxy deja pasar. Sin archivo, ninguno. E15: un dominio con autorización registrada desde
    la interfaz deja de pasar el día siguiente a su «vigente hasta»."""
    ruta = (env.get(VARIABLE_PROXY_DOMINIOS) or "").strip()
    d = _leer_json(ruta, (list, dict)) if ruta else None
    aut = {}
    if isinstance(d, dict):
        aut = d.get("autorizaciones") if isinstance(d.get("autorizaciones"), dict) else {}
        d = d.get("allowed_hosts") or d.get("dominios") or []
    hoy = datetime.now(timezone.utc).date().isoformat()
    return sorted({str(x).strip().lower() for x in (d or []) if isinstance(x, str) and x.strip()
                   and str((aut.get(str(x).strip().lower()) or {}).get("vigente_hasta") or "9999-12-31") >= hoy})


# ------------------------------------------------------------------ E15 · dominios autorizados desde la interfaz
import re as _re
_DOMINIO = _re.compile(r"^(?=.{4,253}$)([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")


class DominioInvalido(ValueError):
    pass


def autorizaciones(env: dict) -> list[dict]:
    """Los dominios externos autorizados, con la referencia de su autorización escrita (sin el documento)."""
    ruta = (env.get(VARIABLE_PROXY_DOMINIOS) or "").strip()
    d = _leer_json(ruta, (list, dict)) if ruta else None
    hosts = d if isinstance(d, list) else ((d or {}).get("allowed_hosts") or [])
    aut = (d or {}).get("autorizaciones") if isinstance(d, dict) else {}
    vigentes = set(dominios(env))
    return [{"dominio": h, **((aut or {}).get(h) or {}), "vigente": h in vigentes} for h in sorted({str(x).lower() for x in hosts})]


def _guardar_dominios(env: dict, hosts: list[str], aut: dict) -> None:
    ruta = (env.get(VARIABLE_PROXY_DOMINIOS) or "").strip()
    if not ruta:
        raise DominioInvalido("Este Monitor no tiene configurada la lista de dominios del puesto aislado.")
    cuerpo = json.dumps({"allowed_hosts": sorted(hosts), "autorizaciones": aut}, ensure_ascii=False, indent=1)
    tmp = Path(ruta).with_suffix(".tmp")
    tmp.write_text(cuerpo, "utf-8")
    os.replace(tmp, ruta)
    # la copia que lee Forms (la cuenta restringida solo la lee): vale desde la próxima apertura del puesto
    copia = (entorno_forms(env).get("CAUCE_ALLOWED_HOSTS_FILE") or "").strip()
    if copia:
        try:
            Path(copia).write_text(json.dumps({"allowed_hosts": sorted(dominios(env))}), "utf-8")
        except OSError:
            log.warning("no se pudo actualizar la copia de dominios de Forms: se actualiza al reiniciar Cauce")


def autorizar_dominio(env: dict, dominio: str, usuario: str) -> dict:
    """Registra un dominio para observación y operación (lo decide el administrador; sin documentos dentro del programa).
    No abre nada: el proxy del puesto aislado y Forms lo aplican desde la próxima apertura del puesto."""
    h = (dominio or "").strip().lower().rstrip(".")
    if h.startswith(("http://", "https://")):
        h = h.split("://", 1)[1].split("/", 1)[0]
    if not _DOMINIO.match(h) or h in ("localhost",):
        raise DominioInvalido("Escriba solo el nombre del dominio (p. ej. citas.ejemplo.gob).")
    actual = {x["dominio"]: x for x in autorizaciones(env)}
    hosts = sorted(set(actual) | {h})
    aut = {k: {c: v for c, v in x.items() if c in ("ref", "documento_sha256", "vigente_hasta", "por", "en")} for k, x in actual.items()}
    aut[h] = {"por": usuario[:64], "en": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    _guardar_dominios(env, hosts, aut)
    return {"dominio": h, **aut[h]}


def retirar_dominio(env: dict, dominio: str) -> bool:
    actual = {x["dominio"]: x for x in autorizaciones(env)}
    h = (dominio or "").strip().lower()
    if h not in actual:
        return False
    actual.pop(h)
    aut = {k: {c: v for c, v in x.items() if c in ("ref", "documento_sha256", "vigente_hasta", "por", "en")} for k, x in actual.items()}
    _guardar_dominios(env, sorted(actual), aut)
    return True


def registrado(env: dict, host: str) -> bool:
    """¿Está ese dominio registrado (y vigente) para observación y operación?"""
    return host in set(dominios(env))



def entorno_forms(env: dict) -> dict:
    """El entorno propio de Forms: solo variables CAUCE_* / PLAYWRIGHT_* del archivo, nunca las que decide Monitor."""
    ruta = (env.get(VARIABLE_ENV) or "").strip()
    d = _leer_json(ruta, dict) if ruta else None
    out = {}
    for k, v in (d or {}).items():
        if isinstance(k, str) and isinstance(v, str) and k.startswith(PREFIJOS_ENV) and k not in PROHIBIDAS_ENV:
            out[k] = v
    return out


def estado_firma(env: dict | None = None, ahora: datetime | None = None) -> dict:
    """Vigencia del resultado firmado, SIN ejecutar la sonda (para la pantalla). Nunca rutas ni la clave."""
    env = dict(os.environ if env is None else env)
    ruta_res = (env.get(ais.VARIABLE_RESULTADO) or "").strip()
    ruta_clave = (env.get(ais.VARIABLE_FIRMA) or "").strip()
    if not ruta_res or not ruta_clave:
        return {"configurada": False, "valida": False, "fallos": ["SIN_CONFIGURAR"]}
    try:
        res = json.loads(Path(ruta_res).read_text("utf-8"))
        clave = ais.leer_clave_firma(Path(ruta_clave))
    except Exception as e:  # noqa: BLE001 - sin el texto: podría llevar rutas
        return {"configurada": True, "valida": False, "fallos": [f"NO_SE_PUDO_LEER:{type(e).__name__}"]}
    fallos = ais.comprobar_resultado(res, clave, ahora)
    out = {"configurada": True, "valida": not fallos, "fallos": fallos}
    if "FIRMA_NO_VALIDA" in fallos:
        return out                                  # un archivo manipulado no aporta ningún dato fiable
    out.update({"firmado_por": str(res.get("firmado_por") or "")[:80], "cuenta": res.get("cuenta_operativa")})
    try:
        f = datetime.fromisoformat(str(res.get("firmado_en")))
        f = f if f.tzinfo else f.replace(tzinfo=timezone.utc)
        vence = f + timedelta(days=ais.VIGENCIA_DIAS)
        out.update({"firmado_en": f.isoformat(timespec="seconds"), "vence_en": vence.isoformat(timespec="seconds"),
                    "dias_restantes": max(0, (vence - (ahora or datetime.now(timezone.utc))).days)})
    except (TypeError, ValueError):
        pass
    return out


# ------------------------------------------------------------------------------------------- consulta
def activo() -> bool:
    return _E.estado == ACTIVO


def url_interfaz() -> str | None:
    """Dirección de la interfaz de Forms CON su testigo de sesión (en el fragmento: no viaja al servidor ni queda en
    registros). Forms aislado guarda su testigo en una carpeta que solo lee la cuenta restringida, así que es Monitor
    quien lo genera al lanzarlo y quien se lo entrega a la persona que ya inició sesión en Monitor."""
    with _LOCK:
        if _E.estado != ACTIVO or not _E.sesion or not _E.puerto:
            return None
        return f"http://127.0.0.1:{_E.puerto}/#sesion={_E.sesion}"


def secreto_sesion() -> str | None:
    """El secreto con el que Monitor se identifica ante el Forms que lanzó (y Forms ante Monitor). Solo con el puesto ACTIVO."""
    return _E.secreto if _E.estado == ACTIVO else None


def ocupado() -> bool:
    """Hay un puesto aislado arrancando, activo o cerrándose: nadie más debe lanzar ni sondear como la cuenta."""
    return _E.estado != DETENIDO


def _iso(d: datetime | None) -> str | None:
    return d.isoformat(timespec="seconds") if d else None


def estado(env: dict | None = None) -> dict:
    env = dict(os.environ if env is None else env)
    px = _E.proxy
    out = {"exigido": exigido(env), "laboratorio": entorno.lab_enabled(), "estado": _E.estado, "desde": _iso(_E.desde),
           "comprobado_en": _iso(_E.comprobado_en), "puerta": _E.motivo_puerta, "usuario": _E.usuario,
           "puerto": _E.puerto or puerto_forms(env), "ultimo_fin": _E.ultimo_fin, "firma": estado_firma(env),
           "red": _E.red,
           "proxy": {"activo": px is not None, "puerto": getattr(px, "puerto", None) if px else None,
                     "dominios": sorted(getattr(px, "dominios", []) or []) if px else dominios(env)}}
    try:
        cfg = al.leer_config(env)
        out["cuenta"] = cfg.cuenta if cfg else None
    except al.ErrorAislamiento as e:
        out["cuenta"], out["config_error"] = None, e.codigo
    return out


# ------------------------------------------------------------------------------------------- utilidades
def _puerto_libre(puerto: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", puerto)) != 0


def escucha_de_la_cuenta(puerto: int, cuenta: str) -> bool | None:
    """¿El proceso que escucha en 127.0.0.1:puerto es de la cuenta restringida? None = aún no escucha nadie."""
    import psutil
    try:
        pids = {c.pid for c in psutil.net_connections("tcp")
                if c.status == psutil.CONN_LISTEN and c.laddr and c.laddr.port == puerto and c.pid}
    except psutil.Error:
        return False
    if not pids:
        return None
    de_la_cuenta = {p.pid for p in al.procesos_de_la_cuenta(cuenta)}
    return pids <= de_la_cuenta


def _auditar(db, usuario: str | None, accion: str, detalle: dict) -> None:
    if db is None:
        return
    try:
        with db.session() as s:
            security.audit(s, usuario or "sistema", accion, "forms_puesto", detalle)
    except Exception as e:  # noqa: BLE001 - la auditoría no debe impedir cerrar el puesto
        log.warning("no se pudo auditar %s: %s", accion, type(e).__name__)


def _fin(db, motivo: str, **det) -> None:
    """Deja el estado DETENIDO con el motivo. Siempre se llama con todo ya cerrado."""
    with _LOCK:
        _E.ultimo_fin = {"motivo": motivo, "en": _iso(datetime.now(timezone.utc)), **det}
        usuario = _E.usuario
        _E.estado, _E.desde, _E.proxy, _E.sid, _E.lanzador, _E.puerto = DETENIDO, None, None, None, None, None
        _E.secreto = _E.sesion = None
        _E.red = None
        _E.motivo_parada = None
    _auditar(db, usuario, "puesto_seguro_detenido", {"motivo": motivo, **det})
    log.info("puesto aislado detenido: %s %s", motivo, det)


# ------------------------------------------------------------------------------------------- ciclo de vida
def arrancar(db, usuario: str, env: dict | None = None, esperar_s: float = 0.0) -> dict:
    """Arranca el puesto Forms aislado en segundo plano. `esperar_s` > 0 espera a que esté ACTIVO o falle (pruebas)."""
    env = dict(os.environ if env is None else env)
    if not entorno.lab_enabled():
        raise Negado("SOLO_LABORATORIO", "El puesto Forms aislado solo existe en el laboratorio.", 403)
    puerto = puerto_forms(env)
    if puerto is None:
        raise Negado("PUESTO_NO_CONFIGURADO", "Falta el puerto del puesto Forms aislado en la configuración.", 503)
    with _LOCK:
        if _E.estado != DETENIDO:
            raise Negado("YA_ACTIVO", f"El puesto aislado ya está {_E.estado.lower()}.")
        from . import adaptador
        if adaptador.en_curso() is not None:
            raise Negado("AUTORRELLENO_EN_CURSO", "Hay un autorrellenado de Ventanilla abierto: ciérrelo antes.")
        _E.estado, _E.usuario, _E.puerto, _E.motivo_puerta = COMPROBANDO, usuario, puerto, None
        _E.parar = threading.Event()
        _E.hilo = threading.Thread(target=_ciclo, args=(db, env, puerto), daemon=True, name="puesto-seguro")
        _E.hilo.start()
    fin = time.monotonic() + esperar_s
    while esperar_s and time.monotonic() < fin and _E.estado in (COMPROBANDO, ARRANCANDO):
        time.sleep(0.05)
    return estado(env)


def _ciclo(db, env: dict, puerto: int) -> None:
    proxy = sid = None
    red = None
    tuneles = 0
    cfg = None
    motivo, det = "ERROR", {}
    try:
        # 1. la puerta: firma vigente + misma cuenta + sonda ahora
        ok, texto = _puede_lanzar(env)
        with _LOCK:
            _E.motivo_puerta, _E.comprobado_en = texto, datetime.now(timezone.utc)
        if not ok:
            motivo, det = "PUERTA_CERRADA", {"puerta": texto[:300]}
            return
        cfg = al.leer_config(env)
        if _E.parar.is_set():
            motivo = "CANCELADO"
            return
        # 2. sin duplicados
        if not _puerto_libre(puerto):
            motivo = "PUERTO_OCUPADO"
            return
        # 3. proxy y credencial temporal
        horas = max(1, min(24, _entero(env, VARIABLE_HORAS, 12)))
        registro = (env.get(VARIABLE_PROXY_REGISTRO) or "").strip() or None
        try:
            proxy = _proxy_nuevo(dominios(env), _entero(env, VARIABLE_PROXY_PUERTO, 9399),
                                 Path(registro) if registro else None).iniciar()
        except OSError as e:
            motivo, det = "PROXY_NO_ARRANCA", {"error": type(e).__name__}
            proxy = None
            return
        sid, clave = proxy.nueva_sesion(duracion_s=horas * 3600)
        # 4. entorno limpio de Forms + lanzamiento como la cuenta
        base = {"SYSTEMROOT": env.get("SYSTEMROOT") or os.environ.get("SYSTEMROOT") or r"C:\Windows",
                "PYTHONIOENCODING": "utf-8", **entorno_forms(env),
                "CAUCE_PROXY_URL": f"http://127.0.0.1:{proxy.puerto}", "CAUCE_PROXY_CLAVE": clave}
        del clave
        secreto = secrets.token_urlsafe(32)          # Monitor↔Forms: solo lo tienen este Monitor y ESTE proceso de Forms
        base["CAUCE_MONITOR_SECRETO"] = secreto
        sesion = secrets.token_urlsafe(24)           # testigo de la interfaz: sin él Forms no muestra valores ni actúa
        base["CAUCE_FORMS_SESION"] = sesion
        # E17b: credencial «session» PROPIA de esta sesión del puesto ante Network Engine (solo registrar y latir)
        from ..red_lectura import emisor as em
        if (env.get(em.EMISOR_ENV) or "").strip():
            try:
                red = em.entregar(env, cfg.trabajo, horas)
                base["CAUCE_NE_SESSION_TOKEN_FILE"] = red["archivo"]
                base["CAUCE_NE_PORT"] = str(red["puerto"])
                estado_red = {"credencial": "entregada", "nombre": red["nombre"], "caduca": red["caduca"]}
            except em.SinEmisor as e:
                estado_red = {"credencial": "no_entregada", "motivo": str(e)[:80]}
                log.warning("puesto aislado: Forms arranca sin credencial de Network Engine (%s)", e)
        else:
            estado_red = {"credencial": "no_configurada"}
        with _LOCK:
            _E.red = estado_red
        python = (env.get(ais.VARIABLE_PYTHON) or "").strip()
        forms_dir = (env.get(ais.VARIABLE_FORMS) or "").strip()
        if not python or not forms_dir:
            motivo = "FORMS_NO_CONFIGURADO"
            return
        lz = _fabrica(cfg)
        with _LOCK:
            _E.proxy, _E.sid, _E.lanzador, _E.estado, _E.secreto, _E.sesion = proxy, sid, lz, ARRANCANDO, secreto, sesion
        del secreto, sesion
        if _E.parar.is_set():
            motivo = "CANCELADO"
            return
        threading.Thread(target=_vigilar, args=(env, puerto, cfg.cuenta, lz), daemon=True, name="puesto-seguro-vigia").start()
        res = lz.lanzar([python, "-m", "cauce_form_connector.web.app", "--port", str(puerto), "--no-open"],
                        cwd=forms_dir, env=al.entorno(base, cfg), plazo_s=horas * 3600)
        base.clear()
        motivo = _E.motivo_parada or {"CANCELADO": "DETENIDO_POR_USUARIO", "PLAZO": "PLAZO_AGOTADO"}.get(
            res.estado, "FORMS_TERMINO")
        det = {"codigo_salida": res.codigo_salida, "procesos_eliminados": res.eliminados,
               "sobrevivientes": len(res.sobrevivientes), "duracion_s": res.duracion_s}
    except al.ErrorAislamiento as e:
        motivo, det = "AISLAMIENTO", {"codigo": e.codigo}
    except Exception as e:  # noqa: BLE001 - sin el texto (podría llevar la cuenta o rutas)
        motivo, det = "ERROR", {"error": type(e).__name__}
        log.warning("puesto aislado: error %s", type(e).__name__)
    finally:
        with _LOCK:
            if _E.estado != DETENIDO:
                _E.estado = DETENIENDO
        _E.parar.set()
        if proxy is not None:
            try:
                if sid:
                    tuneles = proxy.revocar(sid)          # corta los túneles abiertos; la credencial deja de valer
                proxy.detener()
            except Exception as e:  # noqa: BLE001
                log.warning("puesto aislado: el proxy no cerró limpio (%s)", type(e).__name__)
        red_revocada = None
        if red is not None:
            from ..red_lectura import emisor as em
            red_revocada = em.revocar(env, red.get("id"), Path(red["archivo"]))
        restos = None
        if cfg is not None:
            try:
                restos = _limpiar(cfg.cuenta)
            except Exception as e:  # noqa: BLE001
                log.warning("puesto aislado: no se pudo comprobar la limpieza (%s)", type(e).__name__)
        _fin(db, motivo, **det, tuneles_cerrados=tuneles, procesos_restantes=restos, credencial_revocada=sid is not None,
             **({"credencial_red_revocada": red_revocada} if red is not None else {}))


def _vigilar(env: dict, puerto: int, cuenta: str, lz) -> None:
    """Espera a que Forms escuche, comprueba que quien escucha es la cuenta, y vigila la firma mientras esté activo."""
    fin = time.monotonic() + ESPERA_PUERTO_S
    quien = None
    while time.monotonic() < fin and not _E.parar.is_set():
        quien = escucha_de_la_cuenta(puerto, cuenta)
        if quien is not None:
            break
        time.sleep(0.25)
    if _E.parar.is_set():
        return
    if quien is not True:
        with _LOCK:
            _E.motivo_parada = "FORMS_NO_ARRANCO" if quien is None else "IDENTIDAD_NO_VERIFICADA"
        lz.cancelar()
        return
    with _LOCK:
        if _E.estado == ARRANCANDO:
            _E.estado, _E.desde = ACTIVO, datetime.now(timezone.utc)
    log.info("puesto aislado ACTIVO en 127.0.0.1:%s como la cuenta restringida", puerto)
    while not _E.parar.wait(PERIODO_VIGILANCIA_S):
        f = estado_firma(env)
        if not f.get("valida"):
            with _LOCK:
                _E.motivo_parada = "FIRMA_DEJO_DE_VALER:" + ",".join(f.get("fallos") or [])[:120]
            lz.cancelar()
            return
        if escucha_de_la_cuenta(puerto, cuenta) is False:
            with _LOCK:
                _E.motivo_parada = "IDENTIDAD_NO_VERIFICADA"
            lz.cancelar()
            return


def detener(espera_s: float = 30.0, motivo: str = "DETENIDO_POR_USUARIO") -> dict:
    with _LOCK:
        hilo, lz = _E.hilo, _E.lanzador
        if _E.estado == DETENIDO:
            return estado()
        _E.motivo_parada = _E.motivo_parada or motivo
        _E.parar.set()
    if lz is not None:
        lz.cancelar()
    if hilo is not None and hilo is not threading.current_thread():
        hilo.join(espera_s)
    return estado()


def apagar() -> None:
    """Al parar Monitor: no deja Forms ni el proxy abiertos."""
    if _E.estado != DETENIDO:
        detener(motivo="MONITOR_SE_APAGA")


def al_arrancar(env: dict | None = None) -> int | None:
    """Al arrancar Monitor con el modo exigido: termina los procesos que quedaran de la cuenta (Monitor murió de golpe)."""
    env = dict(os.environ if env is None else env)
    if not exigido(env):
        return None
    from ..red_lectura import emisor as em
    n = em.revocar_restos(env)              # E17b: credenciales de un puesto que quedó abierto al morir Monitor
    if n:
        log.warning("puesto aislado: revocadas %d credencial(es) de Network Engine de una sesión anterior", n)
    try:
        cfg = al.leer_config(env)
    except al.ErrorAislamiento:
        return None
    if cfg is None:
        return None
    restos = _limpiar(cfg.cuenta)
    if restos:
        log.warning("puesto aislado: quedan %d proceso(s) de la cuenta del conector tras limpiar", restos)
    return restos


def reiniciar_para_pruebas() -> None:
    global _E
    try:
        detener(5)
    finally:
        _E = _Estado()
