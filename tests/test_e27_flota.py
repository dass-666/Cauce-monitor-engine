"""E27 · Monitor lee la flota de Network Engine (domicilios, conexiones, servicios restringidos, operaciones inciertas)
sin direcciones IP y sin romperse con un Network Engine anterior que no envía esos campos."""
from __future__ import annotations

import pytest

from monitoreo.autorrelleno import puesto_seguro as ps
from monitoreo.red_lectura import continuidad as rc

from .test_captura_dia import lab as _lab_dia  # noqa: F401
from .test_consentimiento_v22 import lab as _lab_c, portal  # noqa: F401  (fixtures)
from .test_e12_forms_puesto import forms  # noqa: F401


@pytest.fixture
def lab(_lab_c):
    ps.reiniciar_para_pruebas()
    return _lab_c


def _flota(inciertas=0, bloqueados=(), pausa=False):
    enl = [{"id": "ethernet", "name": "Cable", "role": "principal", "provider": "ISP A", "kind": "ethernet",
            "state": "disponible", "active": True},
           {"id": "telefono", "name": "Teléfono", "role": "respaldo", "provider": "ISP B", "kind": "usb",
            "state": "sin_internet", "active": False}]
    return {"motor_responde": True, "configured": True, "publisher": "activo", "stale": False, "age_s": 2.0,
            "nodes": [{"id": "msi-central", "name": "MSI", "state": "online", "location_id": "central",
                       "status": "activo", "availability": {"display": "disponible"}, "queries": {"active": False},
                       "links": {"reported": True, "continuity": True, "links": enl}}],
            "locations": [{"id": "central", "name": "Oficina", "status": "activo", "services": ["*"], "nodes": ["msi-central"]},
                          {"id": "sin_ubicacion", "name": "Sin domicilio", "nodes": []}],
            "fleet": {"paused_all": pausa, "blocked_services": list(bloqueados), "uncertain_operations": inciertas,
                      "operations": {}}}


def test_resumen_cuenta_domicilios_y_conexiones_sin_ip(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rc, "nodos", lambda env=None: _flota())
    d = lab.c.get("/api/cauce/resumen", headers=lab.h).json()["nodos"]
    assert (d["domicilios"], d["conexiones"], d["conexiones_caidas"]) == (1, 2, 1)
    assert d["inciertas"] == 0 and d["servicios_restringidos"] == [] and d["pausa_general"] is False


def test_inciertas_son_graves_y_servicio_restringido_es_aviso_sin_reintento(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rc, "nodos", lambda env=None: _flota(inciertas=2, bloqueados=["svc-lab"], pausa=True))
    at = lab.c.get("/api/cauce/resumen", headers=lab.h).json()["atencion"]
    assert any(a["nivel"] == "grave" and "2 consulta(s)" in a["texto"] and "no se reenviaron" in a["texto"] for a in at)
    assert any(a["nivel"] == "aviso" and "svc-lab" in a["texto"] and "no se intenta por otra conexión" in a["texto"]
               for a in at)
    assert any(a["nivel"] == "info" and "pausa general" in a["texto"] for a in at)


def test_network_engine_anterior_sin_campos_e27_no_rompe(lab, forms, monkeypatch):  # noqa: F811
    v = _flota()
    for k in ("locations", "fleet"):
        v.pop(k)
    for n in v["nodes"]:
        for k in ("links", "location_id", "status"):
            n.pop(k)
    monkeypatch.setattr(rc, "nodos", lambda env=None: v)
    d = lab.c.get("/api/cauce/resumen", headers=lab.h).json()
    assert (d["nodos"]["domicilios"], d["nodos"]["conexiones"], d["nodos"]["inciertas"]) == (0, 0, 0)
    assert not any("incierto" in a["texto"] for a in d["atencion"])
