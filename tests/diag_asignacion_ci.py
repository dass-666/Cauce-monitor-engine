"""DIAGNOSTICO (solo rama de investigacion): imprime el estado tras el segundo expediente de
test_v17_supervision_agrupada_da_las_mismas_cifras_que_por_operador. No afirma nada: solo datos."""
import json
from datetime import datetime, timezone

from sqlalchemy import select, text

from monitoreo.db import utcnow
from monitoreo.models import Assignment, ChangeEvent, Expediente, Request, SlotState

from .test_captura_dia import asignado, lab, portal  # noqa: F401


def _estado(lab, etiqueta, eid):
    with lab.db.session() as s:
        e = s.get(Expediente, eid)
        req = s.get(Request, e.request_id) if e.request_id else None
        asg = [(a.id, a.status, a.operator_id, a.slot_id) for a in s.scalars(select(Assignment).where(Assignment.request_id == e.request_id))] if req else []
        slots = [(x.id, x.name, x.available, x.held) for x in s.scalars(select(SlotState).order_by(SlotState.id).limit(40))]
        todas = s.scalar(select(text("count(*)")).select_from(Assignment))
        eventos = s.scalar(select(text("count(*)")).select_from(ChangeEvent))
        tz = None
        if lab.db.engine.dialect.name == "postgresql":
            tz = list(s.execute(text("select now(), current_setting('TimeZone')")).one())
        print("DIAG " + json.dumps({
            "etiqueta": etiqueta, "dialecto": lab.db.engine.dialect.name, "py_utcnow": str(utcnow()),
            "py_local": str(datetime.now()), "pg": [str(x) for x in tz] if tz else None,
            "exp_estado": e.estado, "exp_operador": e.operator_id, "req_estado": req.status if req else None,
            "asignaciones_de_la_solicitud": asg, "asignaciones_total": todas, "eventos_de_cambio": eventos,
            "slots": slots[:12], "slots_total": len(slots)}, default=str))


def test_diag_asignacion(lab):  # noqa: F811
    eid, u, h = asignado(lab)
    lab.hasta_fecha(eid, h)
    e2 = lab.crear()
    for i in range(3):
        lab.ciclo()
        _estado(lab, f"tras ciclo {i + 1}", e2["id"])
