"""E18b · Consultas de SOLO LECTURA de Monitor a servicios PROPIOS por la ruta de continuidad de Network Engine.

- Si en Network Engine están activas las consultas seguras (principal y respaldo, «Conexiones → Continuidad»), las
  consultas de Monitor a un servicio propio NO local salen enlazadas a la MISMA IP de origen que el motor tiene asignada
  ahora (principal, o el respaldo tras una pérdida real). Monitor no decide nunca cambiar de conexión: lo hace el motor
  ante una pérdida real confirmada. Así «la conexión que usa el motor» es también la de las consultas de Monitor.
- Un destino local (127.0.0.1, localhost) no usa ninguna conexión física: va directo, como siempre.
- Sin las consultas de continuidad activas, sin credencial emisora o sin respuesta del motor: la ruta de Windows, como
  antes de E18b (nada deja de funcionar).
- Restricciones del servicio (429/503, 401/403/451) por esta ruta: la fuente se DETIENE (suspendida, con el motivo),
  sin cambiar de conexión para superarlas; se reanuda a mano.
- El estado de observación (fingerprints, estado del conector, circuito) y la deduplicación de eventos son los de
  siempre: una consulta que falla durante el corte no genera eventos; la siguiente, por la ruta que tenga el motor,
  compara contra lo ya visto y no repite ninguno.
No toca rutas de Windows ni sesiones de Forms: solo elige la IP de origen de las consultas de Monitor.
"""
from __future__ import annotations

import ipaddress
import os
import threading
import time
from collections import deque
from typing import Any, Mapping, Optional
from urllib.parse import urlsplit

CACHE_S = 3.0
_lock = threading.Lock()
_cache: dict[str, Any] = {"en": 0.0, "v": None}
_nodos_cache: dict[str, tuple] = {}
NODOS_TTL_S = 3.0
_clientes: dict[str, Any] = {}
_registro: deque = deque(maxlen=40)
RESTRICCIONES = {401, 403, 429, 451, 503}


def _local(url: str) -> bool:
    host = (urlsplit(url or "").hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _fuente_motor(env: Mapping[str, str]) -> Optional[dict]:
    from .emisor import SinEmisor, cliente_emisor
    ahora = time.monotonic()
    with _lock:
        if ahora - _cache["en"] < CACHE_S:
            return _cache["v"]
    try:
        v = cliente_emisor(env).continuity_source()
    except SinEmisor:
        v = None
    except Exception:  # noqa: BLE001  motor sin respuesta: la ruta de Windows, como siempre
        v = None
    with _lock:
        _cache.update(en=ahora, v=v)
    return v


def ruta_para(url: str, env: Optional[Mapping[str, str]] = None) -> dict:
    """Cómo sale una consulta de Monitor a ``url``: {"via": local|continuidad|windows, ...}."""
    env = os.environ if env is None else env
    if _local(url):
        return {"via": "local"}
    v = _fuente_motor(env)
    host = (urlsplit(url).hostname or "").lower()
    if v and v.get("activa") and v.get("source_ip") and host in set(v.get("own_hosts") or []):
        return {"via": "continuidad", "ip": v["source_ip"], "conexion": v.get("connection") or {}}
    return {"via": "windows"}


def cliente(ruta: dict):
    """httpx.Client enlazado a la IP de origen de la ruta (uno por IP, reutilizado)."""
    import httpx
    ip = ruta["ip"]
    with _lock:
        c = _clientes.get(ip)
        if c is None:
            c = httpx.Client(transport=httpx.HTTPTransport(local_address=ip), trust_env=False)
            _clientes[ip] = c
        return c


def anotar(url: str, ruta: dict, resultado: str, estado_http: Optional[int] = None) -> None:
    with _lock:
        _registro.appendleft({"ts": time.time(), "host": urlsplit(url).hostname, "via": ruta.get("via"),
                              "conexion": (ruta.get("conexion") or {}).get("name"), "resultado": resultado,
                              "http": estado_http})


def resumen(env: Optional[Mapping[str, str]] = None) -> dict:
    """Para Jornada: la continuidad que ve el motor (permiso read, sin IP) y las últimas consultas de Monitor."""
    env = os.environ if env is None else env
    motor = None
    ruta = (env.get("MONITOREO_NETWORK_TOKEN_FILE") or "").strip()
    if ruta:
        try:
            from .emisor import _importar, _puerto
            motor = _importar(env).CauceReadClient.from_token_file(ruta, port=_puerto(env), timeout=2.0).continuity()
        except Exception:  # noqa: BLE001
            motor = None
    with _lock:
        ult = [dict(x) for x in list(_registro)[:12]]
    return {"motor": motor, "consultas": ult, "motor_responde": motor is not None}


def nodos(env: Optional[Mapping[str, str]] = None) -> dict:
    """E21 · Nodos remotos de Network Engine (permiso read, sin IP ni credenciales): qué nodo ejecuta cada consulta
    autorizada, su estado y el historial. Monitor SOLO lo muestra: no ejecuta nada en los nodos ni elige nodo."""
    # E25: Jornada pide los nodos dos veces por repintado (su tabla y el resumen de «Estado de Cauce»): una lectura de
    # hace menos de NODOS_TTL_S se reutiliza en vez de volver a preguntar a Network Engine. Solo con la configuración
    # del proceso (env=None); los fallos no se guardan.
    usar_cache = env is None
    env = os.environ if env is None else env
    ruta = (env.get("MONITOREO_NETWORK_TOKEN_FILE") or "").strip()
    if not ruta:
        return {"motor_responde": False, "motivo": "no_configurado"}
    with _lock:
        c = _nodos_cache.get(ruta) if usar_cache else None
        if c and time.monotonic() - c[0] < NODOS_TTL_S:
            return dict(c[1])
    try:
        from .emisor import _importar, _puerto
        cc = _importar(env)
        if not hasattr(cc.CauceReadClient, "remote_nodes"):
            return {"motor_responde": False, "motivo": "network_engine_sin_nodos"}
        v = cc.CauceReadClient.from_token_file(ruta, port=_puerto(env), timeout=2.0).remote_nodes()
    except Exception as e:  # noqa: BLE001
        return {"motor_responde": False, "motivo": type(e).__name__}
    out = {"motor_responde": True, **v}
    if usar_cache:
        with _lock:
            _nodos_cache[ruta] = (time.monotonic(), out)
    return dict(out)


def reiniciar_para_pruebas() -> None:
    with _lock:
        _cache.update(en=0.0, v=None)
        _nodos_cache.clear()
        for c in _clientes.values():
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
        _clientes.clear()
        _registro.clear()
