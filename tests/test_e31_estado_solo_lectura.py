"""E31 · D-5: «Estado de Cauce» informativo y de solo lectura en producción (api/cauce.py, GET /api/cauce/estado).

Demuestra: apagado por defecto en producción (404), solo administrador, sin datos sensibles (dirección de Forms,
perfiles, ids de operaciones, cuenta/puertos/dominios del aislamiento), solo GET, y que el autorrelleno sigue sin
montarse en producción."""
from __future__ import annotations

import json

import pytest

from monitoreo.autorrelleno import puesto_seguro as ps
from monitoreo import modulos

from .test_captura_dia import lab as _lab_dia  # noqa: F401
from .test_consentimiento_v22 import asignado, crear, lab as _lab_c, portal  # noqa: F401  (fixtures)
from .test_e12_forms_puesto import forms  # noqa: F401


@pytest.fixture
def lab(_lab_c):
    ps.reiniciar_para_pruebas()
    return _lab_c


def pedir(lab, h=None):
    return lab.c.get("/api/cauce/estado", headers=h or lab.h)


def test_produccion_apagado_por_defecto_da_404(lab, monkeypatch):
    monkeypatch.setenv("MONITOREO_ENTORNO", "produccion")
    monkeypatch.delenv("MONITOREO_ESTADO_CAUCE_PRODUCCION", raising=False)
    assert pedir(lab).status_code == 404


def test_produccion_con_la_variable_responde_al_administrador(lab, monkeypatch):
    monkeypatch.setenv("MONITOREO_ENTORNO", "produccion")
    monkeypatch.setenv("MONITOREO_ESTADO_CAUCE_PRODUCCION", "1")
    r = pedir(lab)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["solo_lectura"] and d["laboratorio"] is False and d["nodos"] == {"configurado": False}
    assert {"monitor", "red", "forms", "aislamiento", "expedientes", "recuperacion", "atencion"} <= set(d)


def test_sin_credencial_o_sin_ser_administrador_no_pasa(lab, monkeypatch):
    monkeypatch.setenv("MONITOREO_ENTORNO", "produccion")
    monkeypatch.setenv("MONITOREO_ESTADO_CAUCE_PRODUCCION", "1")
    assert lab.c.get("/api/cauce/estado").status_code == 401
    crear(lab)
    _eid, _u, h_operador = asignado(lab)
    assert pedir(lab, h_operador).status_code == 403     # un operador no ve el estado de producción


def test_no_lleva_datos_sensibles(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MONITOREO_ENTORNO", "produccion")
    monkeypatch.setenv("MONITOREO_ESTADO_CAUCE_PRODUCCION", "1")
    crear(lab)
    d = pedir(lab).json()
    assert set(d["forms"]) == {"disponible", "motivo", "modalidad", "operaciones"}
    assert "url" not in d["forms"] and "perfiles" not in d["forms"]
    assert "ids_por_revisar" not in json.dumps(d)
    assert set(d["aislamiento"]) <= {"exigido", "estado", "firma", "ultimo_fin", "error", "parte"}
    texto = json.dumps(d)
    for prohibido in ("usuario", "dominios", "proxy", "puerto", "cuenta"):
        assert f'"{prohibido}"' not in texto, prohibido


def test_solo_acepta_lectura(lab, monkeypatch):
    monkeypatch.setenv("MONITOREO_ENTORNO", "produccion")
    monkeypatch.setenv("MONITOREO_ESTADO_CAUCE_PRODUCCION", "1")
    for metodo in ("post", "put", "patch", "delete"):
        assert getattr(lab.c, metodo)("/api/cauce/estado", headers=lab.h).status_code == 405


def test_el_autorrelleno_sigue_sin_montarse_en_produccion():
    assert any(m == "monitoreo.api.autorrelleno" for m, _, _ in modulos.SOLO_LABORATORIO)
    assert not any(m == "monitoreo.api.autorrelleno" for m, _, _ in modulos.FLUJO_ADMIN)
