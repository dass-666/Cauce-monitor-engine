"""E25 · Destino del portal comprobado ANTES de activar el planificador y los observadores.

Incidente E25: una instancia de desarrollo arrancada sin ``MONITOREO_PORTAL_URL`` usó la dirección por defecto
(127.0.0.1:8200), que en la MSI es el portal de citas del laboratorio E14, y su planificador abrió allí una sesión de
eventos. Fuera de producción, el destino del portal se comprueba al arrancar:

- ``MONITOREO_PORTAL_URL`` definido de forma explícita → destino confirmado.
- ``MONITOREO_PORTAL_TOKEN_CONTROL`` definido → el lanzador del laboratorio entregó a SU Monitor el token de control de
  SU portal (así arranca E14) → confirmado.
- ``MONITOREO_PORTAL_IMPLICITO=1`` → quien arranca acepta a sabiendas la dirección por defecto → confirmado.
- Si no, la dirección por defecto es IMPLÍCITA: si en ella ya responde un portal, es de OTRA instancia (esta no tiene su
  token ni lo pidió) y el planificador y los observadores NO se activan. Si no responde nadie, se activan como siempre
  (instalaciones de desarrollo y CI con sus propias fuentes de demostración).

Monitor arranca igual en todos los casos (pantallas, lecturas de solo lectura) y dice por qué no planifica.
En producción no cambia nada: allí el portal lo configura el operador y la comprobación estricta de entorno ya aplica.
"""
from __future__ import annotations

import os
import socket
from typing import Callable, Mapping, Optional

from . import entorno

POR_DEFECTO = "http://127.0.0.1:8200"
_HOST, _PUERTO = "127.0.0.1", 8200


def _ocupado(host: str = _HOST, puerto: int = _PUERTO, timeout: float = 0.5) -> bool:
    """¿Acepta conexiones esa dirección? Solo abre y cierra una conexión TCP: no envía ninguna petición."""
    try:
        with socket.create_connection((host, puerto), timeout=timeout):
            return True
    except OSError:
        return False


def revisar(env: Optional[Mapping[str, str]] = None, ocupado: Callable[[], bool] = _ocupado) -> dict:
    env = os.environ if env is None else env
    ent = (env.get("MONITOREO_ENTORNO") or entorno.DESARROLLO).strip().lower().replace("ó", "o")
    if ent == entorno.PRODUCCION:
        return {"permitido": True, "motivo": "produccion"}
    url = (env.get("MONITOREO_PORTAL_URL") or "").strip()
    if url:
        return {"permitido": True, "motivo": "destino_explicito", "destino": url}
    if (env.get("MONITOREO_PORTAL_TOKEN_CONTROL") or "").strip():
        return {"permitido": True, "motivo": "portal_propio_del_laboratorio", "destino": POR_DEFECTO}
    if (env.get("MONITOREO_PORTAL_IMPLICITO") or "").strip() == "1":
        return {"permitido": True, "motivo": "implicito_aceptado", "destino": POR_DEFECTO}
    if not ocupado():
        return {"permitido": True, "motivo": "implicito_libre", "destino": POR_DEFECTO}
    return {"permitido": False, "motivo": "portal_de_otra_instancia", "destino": POR_DEFECTO,
            "explicacion": f"MONITOREO_PORTAL_URL no está definido y en la dirección por defecto ({POR_DEFECTO}) ya responde "
                           "un portal que no es de esta instancia (por ejemplo, el del laboratorio E14). El planificador y "
                           "los observadores no se activan para no contactarlo. Defina MONITOREO_PORTAL_URL con el portal "
                           "de esta instancia (o MONITOREO_PORTAL_IMPLICITO=1 si de verdad es el suyo)."}
