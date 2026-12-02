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
        self.operaciones: list[dict] = []
        self.consultas: list = []
        self.antiguo = False          # Forms anterior a E13: ignora el filtro y no informa referencias
        self.secreto = None           # E14: secreto compartido con Monitor (None = Forms sin él)
        self.cabeceras: list[dict] = []
        self.trabajo: dict = {}           # E15: lo que Forms tiene preparado (GET /api/trabajo)
        self.envios: list[dict] = []      # E15: confirmaciones pedidas desde la Cola
        self.perfiles = {"tramite_lab": dict(PERFIL), "pendiente": dict(PERFIL, archivo="pendiente", estado="pendiente_revision")}
        yo = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, st, obj):
                b = json.dumps(obj).encode()
                yo.cabeceras.append({k: v for k, v in self.headers.items()})
                self.send_response(st)
                if yo.secreto and self.headers.get("X-Cauce-Reto"):       # como Forms E14: demuestra tener el secreto
                    import hashlib
                    import hmac
                    self.send_header("X-Cauce-Prueba", hmac.new(yo.secreto.encode(), self.headers["X-Cauce-Reto"].encode(),
                                                                hashlib.sha256).hexdigest())
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if self.path == "/api/perfiles-formulario":
                    return self._json(200, [{k: p[k] for k in ("archivo", "nombre", "url", "estado")} for p in yo.perfiles.values()])
                if self.path.startswith("/api/operaciones"):
                    from urllib.parse import parse_qs, urlsplit
                    ref = parse_qs(urlsplit(self.path).query).get("referencia", [None])[0]
                    yo.consultas.append(ref)
                    ops = [o for o in yo.operaciones if ref is None or yo.antiguo or o.get("referencia") == ref]
                    if ref is None:      # como Forms E13: sin filtro no muestra referencias
                        ops = [{k: v for k, v in o.items() if k != "referencia"} for o in ops]
                    return self._json(200, {"operaciones": ops})
                if self.path == "/api/trabajo":
                    return self._json(200, yo.trabajo)
                if self.path == "/api/modalidad":
                    return self._json(200, {"modalidad": "supervisada"})
                if self.path.startswith("/api/perfiles-formulario/"):
                    p = yo.perfiles.get(self.path.rsplit("/", 1)[-1])
                    return self._json(200, p) if p else self._json(404, {"detail": "no existe"})
                return self._json(404, {})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                if self.path == "/api/expediente/enviar":          # E15: como Forms, solo el expediente preparado
                    yo.envios.append(body)
                    if (yo.trabajo.get("expediente_preparado") or {}).get("referencia") != body.get("referencia"):
                        return self._json(409, {"detail": "El expediente preparado en Forms no es ese"})
                    yo.operaciones.append({"id": f"op-{len(yo.envios)}", "estado": "confirmada", "folio": f"LAB-{len(yo.envios)}",
                                           "situacion": "cerrada", "referencia": body.get("referencia")})
                    return self._json(200, {"confirmado_recepcion": True, "nota": "Recepción confirmada", "operacion": {"estado": "confirmada"}})
                yo.recibido.append(body)
                exp = body.get("expediente") or {}
                res = [{"field_key": f"tramite::{c['logico']}", "status": "ok", "expected": "NO DEBE SALIR", "actual": "x",
                        "detail": ""} for c in PERFIL["campos"] if c["ruta"] in exp]
                extra = {}
                if body.get("por_etapas"):        # E14: Forms recorre etapas y se detiene en la 2.ª
                    extra["etapas"] = {"formato": "cauce.etapas.v1", "ruta": [{"etapa": 1}, {"etapa": 2}], "lista_para_envio": False,
                                       "veredicto": {"veredicto": "NECESITA_PERSONA", "motivo": "CAMPO_OBLIGATORIO_NUEVO_SIN_DATO",
                                                     "detalle": "Apareció un obligatorio sin dato.", "campos": ["tramite::rfc"], "etapa": 2}}
                return self._json(200, {"report": {"ok": True, "results": res}, "faltan": [], "perfil": body.get("perfil"),
                                        "estructura": {"coincide": True}, "envio_permitido": True, **extra})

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
        # nunca valores, solo nombres de campos. Se busca el VALOR como dato JSON: con una subcadena, «alta» (tipo de
        # trámite) aparecía dentro de la clave «faltan» y la prueba fallaba según qué expediente le tocara.
        assert json.dumps(v, ensure_ascii=False) not in texto, v
        if len(str(v)) >= 6:
            assert str(v) not in texto, v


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


# ------------------------------------------------------------------------------------------- E13: conciliación
def _op(ref, estado, folio=None, n=1, situacion="cerrada", **kw):
    return dict({"id": f"op_{n:04d}", "creada": f"2026-11-29T00:00:{n:02d}+00:00", "estado": estado, "folio": folio,
                 "verificable": True, "situacion": situacion, "referencia": ref, "perfil": "tramite_lab"}, **kw)


def _conciliar(lab, eid, h=None):
    return lab.c.post(f"/api/expedientes/{eid}/forms-puesto/conciliar", headers=h or lab.h)


def test_conciliar_registra_el_folio_de_su_expediente_y_no_el_de_otro(lab, forms):
    e = crear(lab)
    ref = e["id_registro_previo"] if "id_registro_previo" in e and "•" not in str(e["id_registro_previo"]) else None
    with lab.db.session() as s:
        from monitoreo.models import Expediente
        ref = s.get(Expediente, e["id"]).id_registro_previo
    forms.operaciones = [_op("EXP-OTRO", "confirmada", "LAB-OTRO", 1), _op(ref, "confirmada", "LAB-00009-AAAA", 2)]
    r = _conciliar(lab, e["id"])
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["veredicto"] == "RECIBIDO" and d["folio"] == "LAB-00009-AAAA" and [o["operacion"] for o in d["operaciones"]] == ["op_0002"]
    assert forms.consultas == [ref]                 # pregunta solo por SU expediente
    with lab.db.session() as s:
        ev = s.scalars(select(ExpedienteEvento).where(ExpedienteEvento.expediente_id == e["id"],
                                                      ExpedienteEvento.tipo == "RESULTADO_FORMULARIO")).all()
    assert len(ev) == 1 and ev[0].detalle["veredicto"] == "RECIBIDO" and ev[0].detalle["folio"] == "LAB-00009-AAAA"


@pytest.mark.parametrize("ops,veredicto", [
    (lambda ref: [_op(ref, "confirmada", "F1", 1), _op(ref, "confirmada", "F2", 2)], "DUPLICADO"),
    (lambda ref: [_op(ref, "incierta", None, 1, situacion="pendiente")], "POR_REVISAR"),
    (lambda ref: [_op(ref, "rechazada", None, 1)], "NO_RECIBIDO"),
    (lambda ref: [], "SIN_ENVIO"),
])
def test_conciliar_no_da_por_recibido_lo_incierto_ni_oculta_duplicados(lab, forms, ops, veredicto):
    e = crear(lab)
    with lab.db.session() as s:
        from monitoreo.models import Expediente
        ref = s.get(Expediente, e["id"]).id_registro_previo
    forms.operaciones = ops(ref)
    d = _conciliar(lab, e["id"]).json()
    assert d["veredicto"] == veredicto and (d["folio"] is None) == (veredicto != "RECIBIDO")


def test_forms_antiguo_sin_referencias_lo_dice_claro(lab, forms):
    e = crear(lab)
    forms.antiguo = True
    forms.operaciones = [{"id": "op_1", "estado": "confirmada", "folio": "F"}]
    r = _conciliar(lab, e["id"])
    assert r.status_code == 501 and r.json()["detail"]["codigo"] == "FORMS_SIN_REFERENCIAS"


# ------------------------------------------------------------------------------------------- E14: Forms autenticado
def test_e14_con_secreto_monitor_se_identifica_y_solo_envia_datos_a_quien_demuestra_tenerlo(lab, forms, tmp_path, monkeypatch):
    secreto = "s" * 43
    f = tmp_path / "puesto.secreto"
    f.write_text(secreto, "utf-8")
    monkeypatch.setenv("MONITOREO_FORMS_PUESTO_SECRETO_FILE", str(f))
    e = crear(lab)
    # 1. quien responde NO tiene el secreto (otro programa en el puerto, o un Forms antiguo): no sale ningún dato
    r = _preparar(lab, e["id"])
    assert r.status_code == 502 and r.json()["detail"]["codigo"] == "FORMS_NO_AUTENTICADO", r.text
    assert forms.recibido == []
    assert lab.c.get("/api/forms-puesto", headers=lab.h).json()["disponible"] is False
    # 2. un impostor con OTRO secreto tampoco
    forms.secreto = "x" * 43
    assert _preparar(lab, e["id"]).status_code == 502 and forms.recibido == []
    # 3. el Forms de este laboratorio: Monitor se identifica y los datos viajan
    forms.secreto = secreto
    forms.cabeceras.clear()
    r = _preparar(lab, e["id"])
    assert r.status_code == 200 and len(forms.recibido) == 1, r.text
    assert all(c.get("X-Cauce-Monitor") == secreto and len(c.get("X-Cauce-Reto", "")) >= 16 for c in forms.cabeceras)
    assert len({c["X-Cauce-Reto"] for c in forms.cabeceras}) == len(forms.cabeceras)      # un reto nuevo cada vez
    assert secreto not in r.text
    with lab.db.session() as s:
        au = s.scalars(select(AuditLog)).all()
    assert secreto not in json.dumps([a.detail for a in au])
    # 4. secreto ilegible o demasiado corto: falla cerrado
    f.write_text("corto", "utf-8")
    assert _preparar(lab, e["id"]).json()["detail"]["codigo"] == "FORMS_NO_AUTENTICADO"


def test_e14_por_etapas_viaja_a_forms_y_el_veredicto_vuelve_sin_valores(lab, forms):
    e = crear(lab)
    r = lab.c.post(f"/api/expedientes/{e['id']}/forms-puesto/preparar", headers=lab.h, json={"perfil": "tramite_lab", "por_etapas": True})
    assert r.status_code == 200, r.text
    d = r.json()
    assert forms.recibido[-1].get("por_etapas") is True
    assert d["por_etapas"] is True and d["veredicto"]["veredicto"] == "NECESITA_PERSONA" and d["veredicto"]["etapa"] == 2
    assert d["veredicto"]["etapas"] == 2 and d["veredicto"]["campos"] == ["tramite::rfc"]
    with lab.db.session() as s:
        ev = s.scalars(select(ExpedienteEvento).where(ExpedienteEvento.expediente_id == e["id"],
                                                      ExpedienteEvento.tipo == "FORMULARIO_PREPARADO")).all()
    assert ev[-1].detalle["por_etapas"] is True and ev[-1].detalle["veredicto"] == "NECESITA_PERSONA"
    # sin la casilla no se pide el recorrido por etapas y no hay veredicto
    r = lab.c.post(f"/api/expedientes/{e['id']}/forms-puesto/preparar", headers=lab.h, json={"perfil": "tramite_lab"})
    assert "por_etapas" not in forms.recibido[-1] and r.json()["veredicto"] is None


def test_e15_cola_varios_expedientes_sin_duplicados_y_solo_los_visibles(lab, forms):
    """Cola de Forms: situación de varios expedientes a la vez, sin escribir en su historial; lo ya recibido o por
    revisar no se puede volver a preparar desde la cola; un operador solo ve los suyos."""
    a, b, c = crear(lab), crear(lab), crear(lab)
    with lab.db.session() as s:
        refs = {e["id"]: s.get(__import__("monitoreo.models", fromlist=["Expediente"]).Expediente, e["id"]).id_registro_previo for e in (a, b, c)}
    forms.operaciones = [{"id": "op-a", "estado": "confirmada", "folio": "LAB-1", "situacion": "cerrada", "referencia": refs[a["id"]]},
                         {"id": "op-b", "estado": "incierta", "situacion": "abierta", "referencia": refs[b["id"]]}]
    r = lab.c.get("/api/forms-puesto/cola", headers=lab.h, params={"ids": f"{a['id']},{b['id']},{c['id']},999999"})
    assert r.status_code == 200, r.text
    d = {x["id"]: x for x in r.json()["expedientes"]}
    assert set(d) == {a["id"], b["id"], c["id"]}                                 # el inexistente no aparece
    assert (d[a["id"]]["veredicto"], d[a["id"]]["preparable"], d[a["id"]]["folio"]) == ("RECIBIDO", False, "LAB-1")
    assert (d[b["id"]]["veredicto"], d[b["id"]]["preparable"]) == ("POR_REVISAR", False)
    assert (d[c["id"]]["veredicto"], d[c["id"]]["preparable"]) == ("SIN_ENVIO", True)
    assert refs[a["id"]] not in r.text                                           # la referencia no sale
    with lab.db.session() as s:
        ev = s.scalars(select(ExpedienteEvento).where(ExpedienteEvento.tipo == "RESULTADO_FORMULARIO")).all()
    assert ev == []                                                              # consultar no escribe historial
    op = next(iter(lab.ops.values()))
    r = lab.c.get("/api/forms-puesto/cola", headers=op, params={"ids": f"{a['id']},{b['id']},{c['id']}"})
    assert r.status_code == 200 and r.json()["expedientes"] == []               # no son suyos


def test_e15_cola_confirma_solo_el_preparado_y_no_vuelve_a_preparar_lo_recibido(lab, forms):
    """La Cola confirma el envío (la persona escribe ENVIAR) solo del expediente que Forms tiene preparado y verificado;
    el estado «preparado» sale de Forms, no de la página; lo recibido ya no se prepara."""
    a, b = crear(lab), crear(lab)
    with lab.db.session() as s:
        from monitoreo.models import Expediente
        ref = {e["id"]: s.get(Expediente, e["id"]).id_registro_previo for e in (a, b)}
    env = lambda e, frase="ENVIAR": lab.c.post(f"/api/expedientes/{e['id']}/forms-puesto/enviar", headers=lab.h, json={"frase": frase})
    assert env(a).json()["detail"]["codigo"] == "NO_PREPARADO"                    # nada preparado en Forms
    forms.trabajo = {"en_curso": {"fila": 1}, "expediente_preparado": {"perfil": "tramite_lab", "referencia": ref[a["id"]], "faltan": []},
                     "ultimo_relleno": {"ok": False, "campos_con_diferencias": ["Número de expediente"]}}
    cola = lambda: {x["id"]: x for x in lab.c.get("/api/forms-puesto/cola", headers=lab.h, params={"ids": f"{a['id']},{b['id']}"}).json()["expedientes"]}
    assert cola()[a["id"]]["en_forms"] == "CON_DIFERENCIAS" and cola()[a["id"]]["diferencias"] == ["Número de expediente"]
    assert env(a).json()["detail"]["codigo"] == "NO_PREPARADO" and forms.envios == []      # con diferencias no se envía
    forms.trabajo["ultimo_relleno"] = {"ok": True, "campos_con_diferencias": []}
    assert cola()[a["id"]]["en_forms"] == "PREPARADO" and "en_forms" not in cola()[b["id"]]
    assert env(a, "enviar").status_code == 422                                     # la frase exacta
    assert env(b).json()["detail"]["codigo"] == "NO_PREPARADO"                     # solo el que Forms tiene preparado
    r = env(a)
    assert r.status_code == 200 and (r.json()["veredicto"], r.json()["folio"]) == ("RECIBIDO", "LAB-1"), r.text
    assert forms.envios == [{"referencia": ref[a["id"]], "frase": "ENVIAR"}]
    assert env(a).json()["detail"]["codigo"] == "YA_ENVIADO" and len(forms.envios) == 1      # una confirmación, un envío
    r = _preparar(lab, a["id"])
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "YA_RECIBIDO"             # lo recibido no se prepara
    with lab.db.session() as s:
        tipos = [e.tipo for e in s.scalars(select(ExpedienteEvento).where(ExpedienteEvento.expediente_id == a["id"]))]
    assert "ENVIO_CONFIRMADO" in tipos and "RESULTADO_FORMULARIO" in tipos


def test_e15_ventanilla_solo_verificar_viaja_a_forms_y_no_permite_enviar(lab, forms):
    """Ventanilla: Forms comprueba los datos del expediente con la página del portal de citas sin dejar envío."""
    e = crear(lab)
    r = lab.c.post(f"/api/expedientes/{e['id']}/forms-puesto/preparar", headers=lab.h, json={"perfil": "tramite_lab", "solo_verificar": True})
    assert r.status_code == 200, r.text
    d = r.json()
    assert forms.recibido[-1].get("solo_verificar") is True
    assert d["solo_verificacion"] and d["verificado_sin_diferencias"]
    with lab.db.session() as s:
        ev = s.scalars(select(ExpedienteEvento).where(ExpedienteEvento.expediente_id == e["id"],
                                                     ExpedienteEvento.tipo == "FORMULARIO_PREPARADO")).all()
    assert ev and ev[-1].detalle.get("solo_verificacion") is True
