"""E30 · T8: aviso de operaciones inciertas ANTIGUAS en «Estado de Cauce» (api/cauce.py).

Con un puesto Forms FALSO y la base de laboratorio. Demuestra: una incierta de 25 h genera el aviso y una de 23 h no;
el umbral se puede cambiar; el aviso NO cambia el estado de nada (ni en Forms ni en la base): nada se resuelve,
desbloquea ni reenvía por antigüedad."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from monitoreo.autorrelleno import puesto_seguro as ps
from monitoreo.models import Reservacion

from .test_captura_dia import lab as _lab_dia  # noqa: F401
from .test_consentimiento_v22 import asignado, crear, lab as _lab_c, portal  # noqa: F401  (fixtures)
from .test_e12_forms_puesto import forms  # noqa: F401


@pytest.fixture
def lab(_lab_c):
    ps.reiniciar_para_pruebas()
    return _lab_c


def resumen(lab):
    r = lab.c.get("/api/cauce/resumen", headers=lab.h)
    assert r.status_code == 200, r.text
    return r.json()


def hace(horas: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(hours=horas)).isoformat(timespec="seconds")


def antiguas(d):
    return [a["texto"] for a in d["atencion"] if "sin revisar" in a["texto"]]


def test_forms_incierta_de_25_h_avisa_y_la_de_23_h_no(lab, forms):  # noqa: F811
    forms.operaciones = [{"id": "op-vieja", "estado": "incierta", "situacion": "abierta", "creada": hace(25)},
                         {"id": "op-nueva", "estado": "incierta", "situacion": "abierta", "creada": hace(23)}]
    antes = json.dumps(forms.operaciones, sort_keys=True)
    d = resumen(lab)
    a = d["forms"]["operaciones"]["por_revisar_antiguas"]
    assert a["antiguas"] == 1 and 24.9 <= a["mas_antigua_h"] <= 25.1 and a["sin_fecha"] == 0
    textos = antiguas(d)
    assert len(textos) == 1 and "1 envío(s) de formulario en Forms" in textos[0] and "más de 24 h" in textos[0]
    assert "No se resuelven solas ni se repiten" in textos[0]
    # el aviso solo informa: las operaciones siguen exactamente igual en Forms y siguen contándose por revisar
    assert json.dumps(forms.operaciones, sort_keys=True) == antes
    assert d["forms"]["operaciones"]["por_revisar"] == 2


def test_solo_23_h_no_avisa_y_sin_fecha_se_cuenta_aparte(lab, forms):  # noqa: F811
    forms.operaciones = [{"id": "op-nueva", "estado": "incierta", "situacion": "abierta", "creada": hace(23)},
                         {"id": "op-sin", "estado": "interrumpida", "situacion": "abierta"}]
    d = resumen(lab)
    a = d["forms"]["operaciones"]["por_revisar_antiguas"]
    assert a == {"antiguas": 0, "mas_antigua_h": None, "sin_fecha": 1}
    assert antiguas(d) == []
    assert d["forms"]["operaciones"]["por_revisar"] == 2                  # el aviso general de «por revisar» sigue


def test_umbral_configurable(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setenv("MONITOREO_INCIERTA_ANTIGUA_H", "2")
    forms.operaciones = [{"id": "op-3h", "estado": "incierta", "situacion": "abierta", "creada": hace(3)}]
    textos = antiguas(resumen(lab))
    assert len(textos) == 1 and "más de 2 h" in textos[0]


def test_reservacion_en_verificacion_de_25_h_avisa_y_no_cambia_de_estado(lab, forms):  # noqa: F811
    eid, u, h = asignado(lab)
    with lab.db.session() as s:
        vieja = Reservacion(expediente_id=eid, estado="EN_VERIFICACION")
        vieja.confirmando_desde = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=25)
        s.add(vieja)
        s.flush()
        rid = vieja.id
    d = resumen(lab)
    a = d["expedientes"]["reservaciones_inciertas_antiguas"]
    assert d["expedientes"]["reservaciones_inciertas"] == 1 and a["antiguas"] == 1
    textos = antiguas(d)
    assert len(textos) == 1 and "confirmación(es) de cita" in textos[0]
    with lab.db.session() as s:
        assert s.scalar(select(Reservacion.estado).where(Reservacion.id == rid)) == "EN_VERIFICACION"


def test_reservacion_de_23_h_no_avisa(lab, forms):  # noqa: F811
    eid, u, h = asignado(lab)
    with lab.db.session() as s:
        r = Reservacion(expediente_id=eid, estado="CONFIRMANDO")
        r.confirmando_desde = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=23)
        s.add(r)
    d = resumen(lab)
    assert d["expedientes"]["reservaciones_inciertas_antiguas"]["antiguas"] == 0 and antiguas(d) == []
