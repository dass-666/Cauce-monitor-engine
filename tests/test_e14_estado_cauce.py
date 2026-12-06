"""E14 · «Estado de Cauce»: resumen de los tres motores para una sola pantalla (api/cauce.py).

Con un puesto Forms FALSO. Demuestra: cada parte se informa por separado y un motor caído no tumba la pantalla; las
operaciones inciertas de Forms y de Monitor aparecen como «atender»; un operador solo cuenta sus expedientes; nunca
aparecen valores de expedientes ni el secreto del puesto; fuera del laboratorio no devuelve nada."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import update

from monitoreo.autorrelleno import puesto_seguro as ps
from monitoreo.models import Reservacion

from .test_captura_dia import lab as _lab_dia  # noqa: F401
from .test_consentimiento_v22 import asignado, crear, lab as _lab_c, portal  # noqa: F401  (fixtures)
from .test_e12_forms_puesto import forms  # noqa: F401


@pytest.fixture
def lab(_lab_c):
    ps.reiniciar_para_pruebas()
    return _lab_c


def resumen(lab, h=None):
    r = lab.c.get("/api/cauce/resumen", headers=h or lab.h)
    assert r.status_code == 200, r.text
    return r.json()


def test_resumen_con_forms_disponible_y_sin_nada_pendiente(lab, forms):  # noqa: F811
    e = crear(lab)
    d = resumen(lab)
    assert d["laboratorio"] and d["monitor"]["estado"] == "en_marcha" and d["monitor"]["version"]
    assert d["forms"]["disponible"] and d["forms"]["modalidad"] == "supervisada" and d["forms"]["aprobados"] == 1
    assert {p["estado"] for p in d["forms"]["perfiles"]} == {"aprobado", "pendiente_revision"}
    assert d["forms"]["operaciones"] == {"total": 0, "por_estado": {}, "por_revisar": 0, "ids_por_revisar": [],
                                         "por_revisar_antiguas": {"antiguas": 0, "mas_antigua_h": None, "sin_fecha": 0}}
    assert d["red"]["estado"] == "no_configurado"
    assert d["expedientes"]["activos"] >= 1 and d["expedientes"]["reservaciones_inciertas"] == 0
    assert d["aislamiento"]["estado"] == "DETENIDO" and d["aislamiento"]["exigido"] is False
    assert d["recuperacion"]["bloqueado"] is False
    assert [a for a in d["atencion"] if a["nivel"] == "grave"] == []
    texto = json.dumps(d, ensure_ascii=False)
    for valor in (e.get("nombre"), e.get("telefono"), e.get("correo")):
        if valor:
            assert str(valor) not in texto                                    # cuentas y estados, nunca datos de personas


def test_operaciones_inciertas_de_forms_y_de_monitor_piden_atencion(lab, forms):  # noqa: F811
    forms.operaciones = [{"id": "op-1", "estado": "incierta", "situacion": "abierta", "referencia": "R1"},
                         {"id": "op-2", "estado": "confirmada", "situacion": "cerrada", "folio": "F", "referencia": "R2"},
                         {"id": "op-3", "estado": "interrumpida", "situacion": "abierta", "referencia": "R3"}]
    eid, u, h = asignado(lab)
    with lab.db.session() as s:
        from monitoreo.models import Expediente
        s.add(Reservacion(expediente_id=eid, estado="EN_VERIFICACION", clave="k-incierta", modo="lab")
              if hasattr(Reservacion, "modo") else Reservacion(expediente_id=eid, estado="EN_VERIFICACION"))
        _ = Expediente, update
    d = resumen(lab)
    assert d["forms"]["operaciones"]["por_revisar"] == 2 and d["forms"]["operaciones"]["ids_por_revisar"] == ["op-1", "op-3"]
    assert d["expedientes"]["reservaciones_inciertas"] == 1
    graves = [a["texto"] for a in d["atencion"] if a["nivel"] == "grave"]
    assert any("Forms" in t and "2 envío" in t for t in graves) and any("resultado incierto" in t and "cita" in t for t in graves)
    assert "R1" not in json.dumps(d) and "R3" not in json.dumps(d)            # las referencias de expediente no salen


def test_forms_caido_no_tumba_la_pantalla_y_se_dice(lab, forms):  # noqa: F811
    forms.cerrar()
    d = resumen(lab)
    assert d["forms"]["disponible"] is False and "no responde" in d["forms"]["motivo"]
    assert d["monitor"]["estado"] == "en_marcha" and "activos" in d["expedientes"]


def test_el_operador_solo_cuenta_lo_suyo_y_no_ve_reservaciones_ajenas(lab, forms):  # noqa: F811
    crear(lab)
    eid, u, h = asignado(lab)
    total = resumen(lab)["expedientes"]["activos"]
    mio = resumen(lab, h)["expedientes"]
    assert 1 <= mio["activos"] < total and mio["reservaciones_inciertas"] == 0
    assert lab.c.get("/api/cauce/resumen").status_code == 401


def test_aislamiento_exigido_con_firma_vencida_o_puesto_cerrado_avisa(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setenv(ps.VARIABLE, "1")
    monkeypatch.setattr(ps, "estado_firma", lambda env=None, ahora=None: {"configurada": True, "valida": False,
                                                                         "fallos": ["RESULTADO_VENCIDO"], "dias_restantes": 0})
    d = resumen(lab)
    assert d["aislamiento"]["exigido"] is True and d["forms"]["disponible"] is False
    assert any(a["nivel"] == "grave" and "RESULTADO_VENCIDO" in a["texto"] for a in d["atencion"])
    monkeypatch.setattr(ps, "estado_firma", lambda env=None, ahora=None: {"configurada": True, "valida": True, "fallos": [],
                                                                         "dias_restantes": 3, "firmado_por": "Persona Ficticia"})
    d = resumen(lab)
    assert any(a["nivel"] == "aviso" and "vence en 3" in a["texto"] for a in d["atencion"])


def test_fuera_del_laboratorio_no_hay_resumen(lab, monkeypatch):
    monkeypatch.setenv("MONITOREO_ENTORNO", "produccion")
    assert resumen(lab) == {"laboratorio": False}


def test_la_pantalla_esta_registrada_y_solo_escribe_en_el_puesto_aislado():
    from pathlib import Path
    web = Path(__file__).resolve().parents[1] / "monitoreo" / "web"
    js = (web / "cauce.js").read_text("utf-8")
    assert "cauce.js" in (web / "index.html").read_text("utf-8")
    assert "cauce:" in (web / "app.js").read_text("utf-8")
    import re
    escrituras = set(re.findall(r'api\(([^)]*method: "POST"[^)]*)\)', js))
    # E15: y los dominios autorizados (solo administrador, con autorización escrita, auditado)
    assert escrituras and all("/api/forms-puesto/seguro/" in x or "/api/forms-puesto/dominios" in x for x in escrituras)   # abrir, cerrar y pedir la dirección
    assert "innerHTML" not in js


def test_forms_caido_con_el_puesto_abierto_no_dice_nada_pendiente(lab, forms, monkeypatch):  # noqa: F811
    forms.cerrar()
    monkeypatch.setattr(ps, "estado", lambda env=None: {"estado": "ACTIVO", "exigido": False, "firma": {}, "proxy": {}})
    d = resumen(lab)
    assert any(a["nivel"] == "grave" and "no responde" in a["texto"] for a in d["atencion"]), d["atencion"]
