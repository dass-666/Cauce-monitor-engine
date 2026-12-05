"""E15 · Panel «Jornada»: iniciar, pausar y finalizar respetando lo que ya existía (api/jornada.py)."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select

from monitoreo.models import AuditLog, ObservadorConfig

from .test_captura_dia import lab as _lab_dia  # noqa: F401
from .test_consentimiento_v22 import asignado, crear, lab as _lab_c, portal  # noqa: F401  (fixtures)
from .test_e12_forms_puesto import _preparar, forms, lab  # noqa: F401  (fixtures)


def _obs(lab, clave, activo=True, estado="ACTIVO", motivo=""):
    with lab.db.session() as s:
        s.add(ObservadorConfig(clave=clave, sucursal="SUC-1", tramite="ALTA", activo=activo, estado=estado, motivo=motivo,
                               created_at=datetime(2026, 1, 1), updated_at=datetime(2026, 1, 1)))


def _cfg(lab):
    with lab.db.session() as s:
        return {c.clave: (c.activo, c.estado) for c in s.scalars(select(ObservadorConfig))}


def test_e15_jornada_pausa_observacion_y_preparacion_y_reanuda_solo_lo_suyo(lab, forms, monkeypatch):
    # Sin navegadores en la prueba. El Supervisor que arrancó el lifespan se PARA antes de quitarlo: si solo se
    # sustituye por None, el cierre del lifespan ya no lo ve (el monkeypatch se deshace después) y su hilo sigue
    # vivo el resto de la sesión sobre la misma base; con PostgreSQL compartida se queda arrendamientos de otras
    # pruebas (p. ej. test_reinicio_ordenado_sigue_restaurando_lo_activo[postgres]).
    if getattr(lab.c.app.state, "supervisor", None) is not None:
        lab.c.app.state.supervisor.stop()
    monkeypatch.setattr(lab.c.app.state, "supervisor", None, raising=False)
    _obs(lab, "SUC-1|ALTA")                                                   # observando
    _obs(lab, "SUC-2|ALTA", activo=False, estado="DETENIDO", motivo="detenido por admin")   # la detuvo una persona
    _obs(lab, "SUC-3|ALTA", activo=False, estado="DETENIDO_POR_FALLOS", motivo="reinicios")
    j = lab.c.get("/api/jornada", headers=lab.h).json()
    assert j["estado"] == "SIN_INICIAR" and j["puede_controlar"]
    assert {f["clave"]: f["situacion"] for f in j["fuentes"]} == {"SUC-1|ALTA": "OBSERVANDO", "SUC-2|ALTA": "DETENIDA", "SUC-3|ALTA": "FALLO"}
    e = crear(lab)
    assert _preparar(lab, e["id"]).status_code == 200                         # sin jornada, todo como antes

    assert lab.c.post("/api/jornada/iniciar", headers=lab.h).json()["estado"] == "EN_CURSO"
    assert lab.c.post("/api/jornada/iniciar", headers=lab.h).status_code == 409
    r = lab.c.post("/api/jornada/pausar", headers=lab.h)
    assert r.status_code == 200 and r.json()["observadores_detenidos"] == 1, r.text
    assert _cfg(lab)["SUC-1|ALTA"] == (False, "DETENIDO")
    j = lab.c.get("/api/jornada", headers=lab.h).json()
    assert j["estado"] == "EN_PAUSA" and {f["clave"]: f["situacion"] for f in j["fuentes"]}["SUC-1|ALTA"] == "EN_PAUSA"
    r = _preparar(lab, e["id"])                                               # en pausa no se prepara nada nuevo
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "JORNADA_DETENIDA"

    r = lab.c.post("/api/jornada/iniciar", headers=lab.h)                     # reanudar: solo lo que pausó la jornada
    assert r.json()["observadores_reanudados"] == 1
    assert _cfg(lab) == {"SUC-1|ALTA": (True, "ACTIVO"), "SUC-2|ALTA": (False, "DETENIDO"), "SUC-3|ALTA": (False, "DETENIDO_POR_FALLOS")}

    assert lab.c.post("/api/jornada/finalizar", headers=lab.h).json()["estado"] == "FINALIZADA"
    assert _preparar(lab, e["id"]).status_code == 409
    assert lab.c.post("/api/jornada/pausar", headers=lab.h).status_code == 409
    with lab.db.session() as s:
        acc = [a.action for a in s.scalars(select(AuditLog).where(AuditLog.action.like("jornada_%")).order_by(AuditLog.id))]
    assert acc == ["jornada_iniciada", "jornada_pausada", "jornada_reanudada", "jornada_finalizada"]


def test_e15_jornada_solo_la_controla_un_administrador(lab, forms):
    op = next(iter(lab.ops.values()))
    assert lab.c.get("/api/jornada", headers=op).json()["puede_controlar"] is False
    for a in ("iniciar", "pausar", "finalizar"):
        assert lab.c.post(f"/api/jornada/{a}", headers=op).status_code == 403
    assert lab.c.get("/api/jornada").status_code == 401
