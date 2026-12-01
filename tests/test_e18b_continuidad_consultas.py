"""E18b · Consultas de solo lectura de Monitor por la ruta de continuidad de Network Engine.

El motor se sustituye por un doble que dice qué IP de origen tiene asignada la ruta (127.0.0.2 = «principal»,
127.0.0.3 = «respaldo» tras una pérdida real); el servicio propio es un servidor HTTP real en 127.0.0.1 que anota la
IP de origen de cada consulta. Se comprueba con el ciclo de observación real (poll_source): el estado se conserva
durante el corte, no se duplican eventos al recuperar por el respaldo y una restricción del servicio DETIENE la fuente
sin pedir otra conexión."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import func, select

from monitoreo.models import ChangeEvent, Source
from monitoreo.red_lectura import continuidad as rc

from .helpers import Harness


class Servicio:
    def __init__(self):
        self.modo, self.clientes, self.items = "ok", [], [
            {"resource_key": "dia:NOR-1:2026-12-10", "name": "10 dic", "resource_type": "cupo", "available": 2},
            {"resource_key": "dia:NOR-1:2026-12-11", "name": "11 dic", "resource_type": "cupo", "available": 1}]
        yo = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                yo.clientes.append(self.client_address[0])
                if yo.modo == "limit":
                    self.send_response(429)
                    self.send_header("Retry-After", "60")
                    self.end_headers()
                    return
                b = json.dumps({"items": yo.items, "complete": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def cerrar(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def motor(monkeypatch):
    rc.reiniciar_para_pruebas()
    estado = {"v": {"activa": True, "source_ip": "127.0.0.2", "own_hosts": ["127.0.0.1"],
                    "connection": {"id": "win-15", "name": "Wi-Fi", "kind": "wifi"}}}
    monkeypatch.setattr(rc, "_local", lambda url: False)          # el servicio «propio» hace de servicio NO local
    monkeypatch.setattr(rc, "_fuente_motor", lambda env: estado["v"])
    yield estado
    rc.reiniciar_para_pruebas()


def _fuente(db, url):
    with db.session() as s:
        src = Source(code="propio", name="servicio propio", region="NORTE", availability_type="evento",
                     connector_type="http", config={"url": url}, interval_s=5, jitter_pct=0.0, rate_limit_per_min=600)
        s.add(src)
        s.flush()
        return src.id


def _eventos(db, sid):
    with db.session() as s:
        return s.scalar(select(func.count()).select_from(ChangeEvent).where(ChangeEvent.source_id == sid))


def test_corte_respaldo_y_restriccion_con_el_ciclo_real(db, motor, monkeypatch):
    import random
    monkeypatch.setenv("MONITOREO_ALLOWED_HOSTS", "127.0.0.1")
    svc = Servicio()
    try:
        h = Harness(db, random.Random(1))
        sid = _fuente(db, f"http://127.0.0.1:{svc.port}/api")
        out = h.poll(sid)
        assert out.outcome == "OK" and svc.clientes[-1] == "127.0.0.2"           # salió por la «principal»
        n = _eventos(db, sid)
        assert n >= 1
        # corte: el servicio deja de responder; la observación conserva su estado y no inventa eventos
        svc.cerrar()
        h.advance(30)
        out = h.poll(sid)
        assert out.outcome == "ERROR_TEMPORAL" and _eventos(db, sid) == n
        with db.session() as s:
            assert s.get(Source, sid).status == "ACTIVA"
        # el MOTOR confirma la pérdida y pasa la ruta al respaldo: Monitor solo sigue lo que el motor le dice
        motor["v"] = {**motor["v"], "source_ip": "127.0.0.3", "connection": {"id": "win-20", "name": "Teléfono", "kind": "tether"}}
        rc.reiniciar_para_pruebas()
        svc2 = Servicio()
        svc2.items = svc.items
        with db.session() as s:
            src = s.get(Source, sid)
            src.config = {"url": f"http://127.0.0.1:{svc2.port}/api"}
            src.next_poll_at, src.circuit_state, src.consecutive_failures = None, "CERRADO", 0
        h.advance(60)
        out = h.poll(sid)
        assert out.outcome == "OK" and svc2.clientes[-1] == "127.0.0.3"
        assert _eventos(db, sid) == n                                            # nada nuevo: ningún duplicado
        ult = rc.resumen({})["consultas"][0]
        assert (ult["via"], ult["conexion"], ult["resultado"]) == ("continuidad", "Teléfono", "ok")
        # restricción del servicio: la fuente se DETIENE y la ruta no cambia
        svc2.modo = "limit"
        h.advance(60)
        with db.session() as s:
            s.get(Source, sid).next_poll_at = None
        out = h.poll(sid)
        assert out.outcome == "LIMITADO"
        with db.session() as s:
            src = s.get(Source, sid)
            assert src.status == "SUSPENDIDA" and "sin cambiar de conexión" in src.status_reason
        assert motor["v"]["source_ip"] == "127.0.0.3"
        svc2.cerrar()
    finally:
        try:
            svc.cerrar()
        except Exception:  # noqa: BLE001
            pass


def test_sin_continuidad_activa_todo_como_antes(db, motor, monkeypatch):
    import random
    monkeypatch.setenv("MONITOREO_ALLOWED_HOSTS", "127.0.0.1")
    motor["v"] = {"activa": False, "source_ip": None, "own_hosts": ["127.0.0.1"]}
    svc = Servicio()
    try:
        h = Harness(db, random.Random(2))
        sid = _fuente(db, f"http://127.0.0.1:{svc.port}/api")
        assert h.poll(sid).outcome == "OK" and svc.clientes[-1] == "127.0.0.1"
        svc.modo = "limit"
        h.advance(60)
        with db.session() as s:
            s.get(Source, sid).next_poll_at = None
        assert h.poll(sid).outcome == "LIMITADO"
        with db.session() as s:
            assert s.get(Source, sid).status == "ACTIVA"                         # el comportamiento de siempre
        assert rc.resumen({})["consultas"][0]["via"] == "windows"
    finally:
        svc.cerrar()


def test_destino_local_no_usa_ningun_enlace():
    rc.reiniciar_para_pruebas()
    assert rc.ruta_para("http://127.0.0.1:8200/api/dias", {})["via"] == "local"
    assert rc.ruta_para("http://localhost:9370/x", {})["via"] == "local"
