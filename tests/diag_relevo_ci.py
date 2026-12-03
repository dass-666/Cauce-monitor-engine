"""DIAGN??STICO (solo rama de investigaci??n): mide el relevo entre dos planificadores con tiempos reales.
No afirma nada: imprime una l??nea DIAG por vuelta para decidir la causa con datos."""
import asyncio
import json
import time

import pytest

from monitoreo.engine import lease as lease_mod
from monitoreo.engine import scheduler as sch
from monitoreo.engine.params import set_params
from monitoreo.engine.scheduler import Scheduler

from .helpers import Harness, make_source


@pytest.mark.parametrize("vuelta", range(12))
def test_diag_relevo(db, rng, vuelta, monkeypatch):
    make_source(db, interval_s=0.3)
    h = Harness(db, rng)
    h.world.create_item("sim-norte", "K", "Recurso", "NORTE", "entrada", 5, 2)
    with db.session() as s:
        set_params(s, {"tick_segundos": 0.1})
    rec_ms, acq_ms = [], []
    orig_rec = sch.run_recovery
    orig_acq = lease_mod.Lease.acquire_or_renew

    def rec(*a, **k):
        t = time.monotonic()
        try:
            return orig_rec(*a, **k)
        finally:
            rec_ms.append(round((time.monotonic() - t) * 1000))

    def acq(self, now):
        t = time.monotonic()
        try:
            return orig_acq(self, now)
        finally:
            acq_ms.append(round((time.monotonic() - t) * 1000))

    monkeypatch.setattr(sch, "run_recovery", rec)
    monkeypatch.setattr(lease_mod.Lease, "acquire_or_renew", acq)

    async def scenario():
        s1 = Scheduler(db, holder="uno", lease_ttl_s=1.5)
        s2 = Scheduler(db, holder="dos", lease_ttl_s=1.5)
        s1.start()
        await asyncio.sleep(0.4)
        s2.start()
        await asyncio.sleep(1.5)
        roles = sorted([s1.role, s2.role])
        t = time.monotonic()
        await s1.stop()
        stop_ms = round((time.monotonic() - t) * 1000)
        t1 = time.monotonic()
        lider_ms = None
        while time.monotonic() - t1 < 8:
            if s2.role == "LIDER":
                lider_ms = round((time.monotonic() - t1) * 1000)
                break
            await asyncio.sleep(0.02)
        ciclo_ms = round(s2.last_cycle_ms)
        await s2.stop()
        return roles, stop_ms, lider_ms, ciclo_ms

    roles, stop_ms, lider_ms, ciclo_ms = asyncio.run(scenario())
    print("DIAG " + json.dumps({"backend": db.engine.dialect.name, "vuelta": vuelta, "roles_antes": roles, "stop_lider_ms": stop_ms,
                                "s2_lider_tras_stop_ms": lider_ms, "recuperacion_ms": rec_ms, "acquire_max_ms": max(acq_ms or [0]),
                                "acquire_n": len(acq_ms), "ultimo_ciclo_ms": ciclo_ms, "pasa_con_1s": bool(lider_ms is not None and lider_ms <= 1000)}))
