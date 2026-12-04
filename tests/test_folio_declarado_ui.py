"""Prueba de navegador (Chromium real) de los mensajes de Ventanilla con un folio DECLARADO.

Condición 3 de Diego (04-12): «cita confirmada» solo cuando la respuesta demuestre explícitamente la confirmación.
El guion `scripts/prueba_folio_declarado_ui.js` maneja la interfaz real de Monitor servida por uvicorn sobre la misma
base del laboratorio (datos ficticios, 127.0.0.1). Sin Node + playwright se omite, salvo con
MONITOREO_EXIGIR_NAVEGADOR=1 (el paso de CI que la ejecuta tras preparar el navegador): entonces falla.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from monitoreo import navegador
from monitoreo.models import CapturaManual, Reservacion

from .captura_util import OP_PWD
from .test_autorrelleno_coincidencia import esperar, lab, portal, preparar_coincidencia, pulsar  # noqa: F401
from .test_folio_declarado import lista_sin_via, nada_confirmado

ROOT = Path(__file__).resolve().parent.parent
GUION = ROOT / "scripts" / "prueba_folio_declarado_ui.js"


def _hay_playwright() -> bool:
    return bool(shutil.which("node")) and subprocess.run(
        ["node", "-e", "require('playwright')"], capture_output=True, cwd=str(ROOT / "scripts"),
        env=navegador.entorno()).returncode == 0


def _puerto() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_ventanilla_solo_dice_cita_confirmada_cuando_la_respuesta_lo_demuestra(lab, tmp_path):
    if lab.db.engine.dialect.name != "sqlite":
        pytest.skip("la interfaz es la misma con PostgreSQL; la concurrencia en PostgreSQL la cubre otra prueba")
    if not _hay_playwright():
        if os.environ.get("MONITOREO_EXIGIR_NAVEGADOR") == "1":
            pytest.fail("MONITOREO_EXIGIR_NAVEGADOR=1 y no hay Node + playwright")
        pytest.skip("requiere Node + playwright")
    k = lista_sin_via(lab, lab.ops["op1"])
    puerto = _puerto()
    server = uvicorn.Server(uvicorn.Config(lab.c.app, host="127.0.0.1", port=puerto, log_level="warning",
                                           lifespan="off"))
    hilo = threading.Thread(target=server.run, daemon=True)
    hilo.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.05)
    entrada = tmp_path / "entrada.json"
    entrada.write_text(json.dumps({"operador": ["op1", OP_PWD], "atencion": k["aid"], "reservacion": k["rid"],
                                   "folio": "LAB-DECL-0001"}), encoding="utf-8")
    try:
        p = subprocess.run(["node", str(GUION), f"http://127.0.0.1:{puerto}", str(entrada)], capture_output=True,
                           text=True, timeout=180, cwd=str(ROOT / "scripts"), env=navegador.entorno())
    finally:
        server.should_exit = True
        hilo.join(10)
    linea = next((x for x in p.stdout.splitlines() if x.startswith("RESULTADO ")), None)
    assert linea, p.stdout[-2000:] + p.stderr[-2000:]
    res = json.loads(linea[len("RESULTADO "):])
    assert not res.get("fallo"), json.dumps(res, ensure_ascii=False, indent=1)
    assert [x["paso"] for x in res["pasos"]] == [
        "1_declarar_avisa_pendiente_y_no_cita", "2_verificar_sin_via_sigue_pendiente",
        "3_respuesta_2xx_sin_confirmacion_no_dice_cita", "4_confirmacion_demostrada_si_dice_cita",
        "5_regla_solo_con_confirmacion_explicita", "sin_errores_js"]
    # lo que el navegador hizo de verdad en el servidor: una constancia pendiente y nada confirmado
    with lab.db.session() as s:
        assert [(c.folio, c.estado) for c in s.query(CapturaManual)] == [("LAB-DECL-0001", "DECLARADA")]
        assert s.get(Reservacion, k["rid"]).estado == "PREPARADA"
    nada_confirmado(lab, k)
