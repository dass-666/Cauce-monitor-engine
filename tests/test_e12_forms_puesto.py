"""E12 · Monitor → puesto Forms del laboratorio: elegir el expediente en Monitor en vez de cargar un JSON en Forms.

Un puesto Forms FALSO (servidor HTTP local) guarda lo que recibe. Demuestra: solo viajan los datos que usa el perfil
elegido; sin consentimiento vigente, con un perfil sin aprobar, fuera del laboratorio o con una dirección de puesto
no local no sale ningún dato; un operador no prepara expedientes ajenos; el historial y la auditoría guardan nombres
de campos, nunca valores. Datos FICTICIOS y portal de laboratorio propio (127.0.0.1)."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from sqlalchemy import select

from monitoreo.models import AuditLog, ExpedienteEvento

from .test_consentimiento_v22 import asignado, crear, lab as _lab_c, portal  # noqa: F401  (fixtures)
from .test_captura_dia import lab as _lab_dia  # noqa: F401

PERFIL = {"archivo": "tramite_lab", "perfil": "tramite_lab", "nombre": "Trámite de laboratorio", "estado": "aprobado",
          "url": "http://127.0.0.1:9/tramite",
          "campos": [{"logico": "expediente", "ruta": "id_registro_previo"}, {"logico": "nombre", "ruta": "nombre"},
                     {"logico": "correo", "ruta": "correo"}, {"logico": "telefono", "ruta": "telefono"},
                     {"logico": "tipo", "ruta": "tipo_tramite"}, {"logico": "nota", "ruta": "@manual"}]}


class FormsFalso:
    def __init__(self):
        self.recibido: list[dict] = []
        self.perfiles = {"tramite_lab": dict(PERFIL), "pendiente": dict(PERFIL, archivo="pendiente", estado="pendiente_revision")}
        yo = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, st, obj):
                b = json.dumps(obj).encode()
                self.send_response(st)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.path == "/api/perfiles-formulario":
                    return self._json(200, [{k: p[k] for k in ("archivo", "nombre", "url", "estado")} for p in yo.perfiles.values()])
                if self.path == "/api/modalidad":
                    return self._json(200, {"modalidad": "supervisada"})
                if self.path.startswith("/api/perfiles-formulario/"):
                    p = yo.perfiles.get(self.path.rsplit("/", 1)[-1])
                    return self._json(200, p) if p else self._json(404, {"detail": "no existe"})
                return self._json(404, {})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                yo.recibido.append(body)
                exp = body.get("expediente") or {}
                res = [{"field_key": f"tramite::{c['logico']}", "status": "ok", "expected": "NO DEBE SALIR", "actual": "x",
                        "detail": ""} for c in PERFIL["campos"] if c["ruta"] in exp]
                return self._json(200, {"report": {"ok": True, "results": res}, "faltan": [], "perfil": body.get("perfil"),
                                        "estructura": {"coincide": True}, "envio_permitido": True})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def cerrar(self):
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def forms(monkeypatch):
    f = FormsFalso()
    monkeypatch.setenv("MONITOREO_FORMS_PUESTO_URL", f.url)
    yield f
    f.cerrar()


@pytest.fixture
def lab(_lab_c):
    return _lab_c


def _preparar(lab, eid, perfil="tramite_lab", h=None):
    return lab.c.post(f"/api/expedientes/{eid}/forms-puesto/preparar", headers=h or lab.h, json={"perfil": perfil})


def test_estado_lista_perfiles_y_modalidad(lab, forms):
    r = lab.c.get("/api/forms-puesto", headers=lab.h)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["disponible"] and d["modalidad"] == "supervisada"
    assert {(p["archivo"], p["estado"]) for p in d["perfiles"]} == {("tramite_lab", "aprobado"), ("pendiente", "pendiente_revision")}


def test_solo_viajan_los_datos_del_perfil_y_no_quedan_valores_en_monitor(lab, forms):
    e = crear(lab)
    r = _preparar(lab, e["id"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["verificado"] and d["envio_permitido"] and d["expediente"] == e["codigo"]
    assert d["enviados"] == ["correo", "id_registro_previo", "nombre", "telefono", "tipo_tramite"]
    enviado = forms.recibido[-1]
    assert enviado["perfil"] == "tramite_lab"
    assert set(enviado["expediente"]) == set(d["enviados"])                 # minimización: ni fecha, ni región, ni modo
    assert "NO DEBE SALIR" not in r.text                                     # los valores que devuelve Forms no se reenvían
    with lab.db.session() as s:
        ev = s.scalars(select(ExpedienteEvento).where(ExpedienteEvento.expediente_id == e["id"],
                                                      ExpedienteEvento.tipo == "FORMULARIO_PREPARADO")).all()
        au = s.scalars(select(AuditLog).where(AuditLog.action == "forms_puesto_preparar")).all()
    assert len(ev) == 1 and ev[0].detalle["via"] == "forms_puesto" and ev[0].detalle["ok"] is True
    texto = json.dumps([ev[0].detalle] + [a.detail for a in au], ensure_ascii=False)
    for v in enviado["expediente"].values():
        assert str(v) not in texto                                           # nunca valores, solo nombres de campos


def test_sin_consentimiento_no_sale_nada(lab, forms):
    e = crear(lab, consentimiento=False)
    r = _preparar(lab, e["id"])
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "SIN_CONSENTIMIENTO", r.text
    assert forms.recibido == []


def test_perfil_sin_aprobar_o_inexistente_no_saca_datos(lab, forms):
    e = crear(lab)
    r = _preparar(lab, e["id"], "pendiente")
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "PERFIL_NO_APROBADO"
    r = _preparar(lab, e["id"], "no_existe")
    assert r.status_code == 404
    assert _preparar(lab, e["id"], "../x").status_code == 422
    assert forms.recibido == []


def test_operador_no_prepara_expedientes_ajenos(lab, forms):
    eid, u, h = asignado(lab)
    otro = next(k for k in lab.ops if k != u)
    assert _preparar(lab, eid, h=lab.ops[otro]).status_code == 404
    assert forms.recibido == []
    assert _preparar(lab, eid, h=h).status_code == 200                     # el operador asignado sí
    assert len(forms.recibido) == 1


def test_puesto_no_local_o_produccion_se_rechazan(lab, forms, monkeypatch):
    e = crear(lab)
    monkeypatch.setenv("MONITOREO_FORMS_PUESTO_URL", "http://192.168.1.20:9265")
    assert lab.c.get("/api/forms-puesto", headers=lab.h).json()["disponible"] is False
    assert _preparar(lab, e["id"]).status_code == 503
    monkeypatch.setenv("MONITOREO_FORMS_PUESTO_URL", forms.url)
    monkeypatch.setenv("MONITOREO_ENTORNO", "produccion")
    assert _preparar(lab, e["id"]).status_code == 403
    assert forms.recibido == []


def test_forms_apagado_da_un_aviso_claro(lab, forms, monkeypatch):
    e = crear(lab)
    monkeypatch.setenv("MONITOREO_FORMS_PUESTO_URL", "http://127.0.0.1:9")
    r = _preparar(lab, e["id"])
    assert r.status_code == 503 and r.json()["detail"]["codigo"] == "FORMS_NO_RESPONDE"
