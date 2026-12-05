"""E25 · Destino del portal confirmado ANTES de activar el planificador y los observadores.

Incidente E25: una instancia de desarrollo arrancada sin ``MONITOREO_PORTAL_URL`` usó la dirección por defecto
(127.0.0.1:8200), que en la MSI es el portal de citas del laboratorio E14, y su planificador abrió allí una sesión de
eventos. Fuera de producción, el planificador y los observadores solo se activan si el destino del portal está
CONFIRMADO para esta instancia:

- ``MONITOREO_PORTAL_URL`` definido de forma explícita, o
- ``MONITOREO_PORTAL_TOKEN_CONTROL`` definido: el lanzador del laboratorio entrega a SU Monitor el token de control de
  SU portal (así arranca E14), o
- ``MONITOREO_PORTAL_IMPLICITO=1``: quien arranca acepta a sabiendas la dirección por defecto.

Si no, Monitor arranca igual (pantallas, lecturas de solo lectura) pero sin planificador ni observadores, y lo dice.
En producción no cambia nada: allí el portal lo configura el operador y la comprobación estricta de entorno ya aplica.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional

from . import entorno

POR_DEFECTO = "http://127.0.0.1:8200"


def revisar(env: Optional[Mapping[str, str]] = None) -> dict:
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
    return {"permitido": False, "motivo": "destino_sin_confirmar", "destino": POR_DEFECTO,
            "explicacion": f"MONITOREO_PORTAL_URL no está definido: la dirección por defecto ({POR_DEFECTO}) puede ser el "
                           "portal de OTRA instancia (por ejemplo, el laboratorio E14). El planificador y los observadores "
                           "no se activan. Defina MONITOREO_PORTAL_URL (o MONITOREO_PORTAL_IMPLICITO=1 si de verdad es el "
                           "portal de esta instancia)."}
