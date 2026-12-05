"""E25 · Simplificación operativa: salud de Cauce con los nodos remotos, lectura de nodos compartida y asistente de
validaciones físicas A–G (veredicto solo con evidencia, nunca a mano)."""
from __future__ import annotations

import time

import pytest

from monitoreo.api import validaciones as V
from monitoreo.autorrelleno import puesto_seguro as ps
from monitoreo.red_lectura import continuidad as rc
from monitoreo.red_lectura import emisor as em

from .test_captura_dia import lab as _lab_dia  # noqa: F401
from .test_consentimiento_v22 import lab as _lab_c, portal  # noqa: F401  (fixtures)
from .test_e12_forms_puesto import forms  # noqa: F401


@pytest.fixture
def lab(_lab_c):
    ps.reiniciar_para_pruebas()
    return _lab_c


def _nodos(publisher="activo", stale=False, display="disponible", since=None):
    return {"motor_responde": True, "configured": True, "publisher": publisher, "stale": stale, "age_s": 400.0 if stale else 1.0,
            "nodes": [{"id": "nodo-prueba", "name": "Casa de Ronaldo (prueba)", "state": "online",
                       "availability": {"display": display, "since": since}, "queries": {"active": False}}]}


# ------------------------------------------------------------------ Estado de Cauce: nodos remotos y qué hacer
def test_resumen_incluye_los_nodos_y_pide_reanudar_un_publicador_parado(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rc, "nodos", lambda env=None: _nodos("detenido", True))
    d = lab.c.get("/api/cauce/resumen", headers=lab.h).json()
    assert d["nodos"]["configurado"] and d["nodos"]["antiguo"] and d["nodos"]["nodos"][0]["nombre"] == "Casa de Ronaldo (prueba)"
    graves = [a for a in d["atencion"] if a["nivel"] == "grave"]
    assert any("no se actualizan" in a["texto"] and "Detener todo" in a["texto"] and a["ir"] == "jornada" for a in graves)
    assert "100." not in str(d["nodos"])                                    # sin direcciones


def test_nodo_desconectado_es_un_aviso_y_uno_sano_no_dice_nada(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rc, "nodos", lambda env=None: _nodos(display="desconectado"))
    at = lab.c.get("/api/cauce/resumen", headers=lab.h).json()["atencion"]
    assert any(a["nivel"] == "aviso" and "no responde" in a["texto"] for a in at)
    monkeypatch.setattr(rc, "nodos", lambda env=None: _nodos())
    at = lab.c.get("/api/cauce/resumen", headers=lab.h).json()["atencion"]
    assert not any("nodo" in a["texto"].lower() for a in at)


def test_nodos_no_configurados_no_piden_atencion(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rc, "nodos", lambda env=None: {"motor_responde": False, "motivo": "no_configurado"})
    d = lab.c.get("/api/cauce/resumen", headers=lab.h).json()
    assert d["nodos"] == {"configurado": False, "motivo": "no_configurado"}
    assert not any("nodo" in a["texto"].lower() for a in d["atencion"])


# ------------------------------------------------------------------ una lectura de nodos sirve a Jornada y al resumen
def test_lectura_de_nodos_reutilizada_unos_segundos_y_fallos_no_guardados(monkeypatch):
    llamadas = []

    class Cli:
        def remote_nodes(self):
            llamadas.append(1)
            return {"configured": True, "publisher": "activo", "stale": False, "nodes": []}

    class Lector:
        remote_nodes = True

        @staticmethod
        def from_token_file(ruta, port, timeout):
            return Cli()

    monkeypatch.setattr(em, "_importar", lambda env: type("CC", (), {"CauceReadClient": Lector}))
    monkeypatch.setenv("MONITOREO_NETWORK_TOKEN_FILE", "x-e25")
    rc.reiniciar_para_pruebas()
    assert rc.nodos()["motor_responde"] and rc.nodos()["motor_responde"]
    assert len(llamadas) == 1                                                # la segunda, de la memoria
    monkeypatch.setattr(rc, "NODOS_TTL_S", 0.0)
    rc.nodos()
    assert len(llamadas) == 2                                                # caducada: se vuelve a preguntar
    rc.reiniciar_para_pruebas()

    def roto(env):
        raise OSError("apagado")
    monkeypatch.setattr(em, "_importar", roto)
    monkeypatch.setattr(rc, "NODOS_TTL_S", 3.0)
    assert rc.nodos() == {"motor_responde": False, "motivo": "OSError"}
    assert rc.nodos()["motor_responde"] is False                            # un fallo no queda guardado como bueno
    rc.reiniciar_para_pruebas()




# ------------------------------------------------------------------ validaciones físicas: criterios con evidencia
D, S = "disponible", "sin_servicio"


def _l(ts, eth=None, wifi=None, tel=None, internet="DISPONIBLE", origen="MEDIDO", ant=2.0, medida=5.0, usa=None,
       usa_hace=3.0, conm=0, nodos=(), pub=True, perdidas=(), momento=None, eth_enlace=None, salida=None, salidas=None):
    e = {k: {"estado": v, "enlace": (eth_enlace if k == "ethernet" else None) or ("activo" if v == D else "sin enlace"),
             "medida_hace_s": medida} for k, v in (("ethernet", eth), ("wifi", wifi), ("telefono", tel)) if v}
    x = {"ts": ts, "procedencia": "directa", "network_engine": "disponible", "internet": internet, "origen": origen,
         "ne_antiguedad_s": ant, "enlaces": e, "perdidas": list(perdidas),
         "continuidad": {"activa": usa is not None, "usada": usa, "usada_hace_s": usa_hace, "conmutaciones": conm,
                         "salida": salida, "salidas_publicas": salidas},
         "publicador_al_dia": pub, "nodos": list(nodos)}
    if momento:
        x["momento"] = momento
    return x


def _n(estado, nid="nodo-ronaldo", fallos=0, rec=None, caido=None, ult=None, arr=None, antigua=False):
    return {"id": nid, "disponibilidad": estado, "estado": estado, "info_antigua": antigua, "fallos_seguidos": fallos,
            "recuperado_en": rec, "caido_desde": caido, "ultimo_fallo": ult, "agente_arranco": arr}


def _r(lect=(), evs=(), nodo=None, **kw):
    return {"lecturas": list(lect), "evidencias": list(evs), "nodo": nodo, "sid": None, "marcas": [], **kw}


def test_1_solo_mediciones_reales_y_recientes():
    t = 1_000_000.0
    for malo in ({"origen": None}, {"origen": "SIMULADO"}, {"ant": 400.0}, {"medida": 900.0}):
        lect = [_l(t + i * 5, eth=D, wifi=S, tel=S, **malo) for i in range(70)]
        assert V.evaluar("A", _r(lect))["estado"] == "NO_CONCLUYENTE", malo
    assert V.no_real(_l(t, eth=D, origen="MEDIDO"), ("ethernet",)) is None


def test_2_a_exige_cobertura_continua_de_cinco_minutos():
    t = 1_000_000.0
    ok = [_l(t + i * 5, eth=D, wifi=S, tel=S) for i in range(62)]                  # 305 s, una lectura cada 5 s
    assert V.evaluar("A", _r(ok))["estado"] == "PASA"
    assert V.evaluar("A", _r(ok[:30]))["estado"] == "EN_CURSO"
    # dos lecturas separadas 5 min sin nada en medio: sin eventos, pero sin cobertura no prueba nada
    assert V.evaluar("A", _r([ok[0], ok[-1]]))["estado"] == "NO_CONCLUYENTE"
    con_hueco = ok[:20] + ok[30:]
    assert V.evaluar("A", _r(con_hueco))["estado"] == "NO_CONCLUYENTE"


def test_3_b_y_c_exigen_uso_efectivo_sin_ethernet():
    t = 1_000_000.0
    base = dict(eth=S, wifi=D, tel=D)
    assert V.evaluar("B", _r([_l(t, usa="wifi", salida="publica", **base)]))["estado"] == "PASA"
    # E27: con el servicio en 127.0.0.1 (E26) el uso se ve pero la salida pública no: NO concluyente, nunca PASA
    assert V.evaluar("B", _r([_l(t, usa="wifi", salida="privada", **base)]))["estado"] == "NO_CONCLUYENTE"
    assert V.evaluar("B", _r([_l(t, usa="wifi", **base)]))["estado"] == "NO_CONCLUYENTE"          # NE anterior
    assert V.evaluar("B", _r([_l(t, **base)]))["estado"] == "NO_CONCLUYENTE"          # adaptadores sí, uso sin demostrar
    assert V.evaluar("B", _r([_l(t, usa="wifi", usa_hace=600, **base)]))["estado"] == "NO_CONCLUYENTE"
    assert V.evaluar("B", _r([_l(t, usa="ethernet", **base)]))["estado"] == "FALLA"
    assert V.evaluar("B", _r([_l(t, usa="wifi", eth=S, wifi=D, tel=D, eth_enlace="activo")]))["estado"] == "FALLA"
    c = [_l(t, usa="wifi", conm=0, momento="antes", salida="publica", **base),
         _l(t + 60, eth=S, wifi=S, tel=D, usa="tether", conm=1, momento="durante", salida="publica"),
         _l(t + 120, usa="wifi", conm=1, momento="despues", salida="publica", salidas="distintas", **base)]
    ok = V.evaluar("C", _r(c))
    assert ok["estado"] == "PASA" and ok["independencia"]["estado"] == "SALIDAS_DISTINTAS"
    # E27: conmutación en el equipo sin servicio externo -> NO concluyente (127.0.0.1 no demuestra salida a internet)
    sin_ext = [dict(x, continuidad=dict(x["continuidad"], salida="privada", salidas_publicas="sin_evidencia")) for x in c]
    assert V.evaluar("C", _r(sin_ext))["estado"] == "NO_CONCLUYENTE"
    sin_ext_una = [c[0], dict(c[1], continuidad=dict(c[1]["continuidad"], salida="privada")), c[2]]
    assert V.evaluar("C", _r(sin_ext_una))["estado"] == "NO_CONCLUYENTE"     # basta una lectura sin servicio externo
    # E27.1: la continuidad NO depende de IP públicas distintas; la independencia de proveedor va APARTE
    igual = c[:2] + [dict(c[2], continuidad=dict(c[2]["continuidad"], salidas_publicas="alguna_igual"))]
    vi = V.evaluar("C", _r(igual))
    assert vi["estado"] == "PASA" and vi["independencia"]["estado"] == "MISMA_SALIDA", vi
    sin_ev = c[:2] + [dict(c[2], continuidad=dict(c[2]["continuidad"], salidas_publicas="sin_evidencia"))]
    vs = V.evaluar("C", _r(sin_ev))
    assert vs["estado"] == "PASA" and vs["independencia"]["estado"] == "SIN_EVIDENCIA", vs
    assert any("no cuenta para C" in m for m in vs["motivos"])
    sin_uso = [c[0], _l(t + 60, eth=S, wifi=S, tel=D, usa="wifi", conm=1, momento="durante"), c[2]]
    assert V.evaluar("C", _r(sin_uso))["estado"] == "FALLA"                             # el teléfono no se llegó a usar
    sin_conm = [c[0], _l(t + 60, eth=S, wifi=S, tel=D, usa="tether", conm=0, momento="durante"), c[2]]
    assert V.evaluar("C", _r(sin_conm))["estado"] == "FALLA"


def _informe(sid, beats=300, recargas=0):
    return {"sid": sid, "beats": beats, "gaps": [{"from": 100.0, "to": 104.0, "seconds": 4.0, "beats_lost": 3}],
            "max_gap_s": 4.0, "page_reloads": recargas, "source_ips": [{"ip": "100.64.0.1", "from": 0.0, "to": 300.0, "beats": beats}],
            "last_beat_age_s": 20.0}


def test_4_d_estructura_identidad_tiempo_y_duplicados():
    t = 1_000_000.0
    sid = {"sid": "e25d-abc", "ts": t}
    c_durante = _l(t + 150, eth=S, wifi=S, tel=D, usa="tether", conm=1, momento="durante")
    todo = {"C": {"lecturas": [c_durante]}}
    ev = lambda ts, j: {"ts": ts, "por": "admin", "procedencia": "manual", "texto": "{}", "json": j}  # noqa: E731
    rep = ev(t + 330, _informe("e25d-abc"))                    # sesión ≈ t+10 … t+310: cubre la lectura «durante»
    stats = ev(t + 340, {"writes": {"k1": 1, "k2": 1}})
    v = V.evaluar("D", _r(evs=[rep, stats], sid=sid), todo)
    assert v["estado"] == "PASA" and v["procedencia"] == "manual"
    assert V.evaluar("D", _r(evs=[rep], sid=sid), todo)["estado"] == "NO_CONCLUYENTE"            # sin /stats
    assert V.evaluar("D", _r(evs=[rep, ev(t + 340, {"writes": {"k1": 2}})], sid=sid), todo)["estado"] == "FALLA"
    assert V.evaluar("D", _r(evs=[ev(t + 330, _informe("otro")), stats], sid=sid), todo)["estado"] == "NO_CONCLUYENTE"
    roto = {k: v for k, v in _informe("e25d-abc").items() if k != "source_ips"}
    assert V.evaluar("D", _r(evs=[ev(t + 330, roto), stats], sid=sid), todo)["estado"] == "NO_CONCLUYENTE"
    assert V.evaluar("D", _r(evs=[rep, stats], sid=sid), {"C": {"lecturas": []}})["estado"] == "NO_CONCLUYENTE"
    assert V.evaluar("D", _r(evs=[rep, stats], sid=None), todo)["estado"] == "NO_CONCLUYENTE"   # sin sid de este intento


def _seq(t, *nodos, pub=True):
    return [_l(t + i * 5, nodos=[n, _n("disponible", nid="otro")], pub=pub) for i, n in enumerate(nodos)]


def test_5_y_6_e_nodo_elegido_y_secuencia_completa():
    t = 1_000_000.0
    seq = _seq(t, _n(D), _n("degradado", fallos=1), _n("degradado", fallos=2), _n("desconectado", fallos=3, caido=t + 15),
               _n("recuperando", caido=t + 15), _n("recuperado", rec=t + 25), _n(D, rec=t + 25))
    assert V.evaluar("E", _r(seq))["estado"] == "SIN_EVIDENCIA"                       # sin nodo elegido
    assert V.evaluar("E", _r(seq, nodo="nodo-ronaldo"))["estado"] == "PASA"
    assert V.evaluar("E", _r(seq, nodo="otro"))["estado"] == "EN_CURSO"               # el otro nodo no se cayó
    sin_deg = _seq(t, _n(D), _n("desconectado", fallos=3, caido=t), _n("recuperado", rec=t + 10), _n(D, rec=t + 10))
    assert V.evaluar("E", _r(sin_deg, nodo="nodo-ronaldo"))["estado"] == "NO_CONCLUYENTE"
    sin_conf = seq[:5]                                                                # «recuperando» no es confirmada
    assert V.evaluar("E", _r(sin_conf, nodo="nodo-ronaldo"))["estado"] == "EN_CURSO"
    assert V.evaluar("E", _r(_seq(t, *[s["nodos"][0] for s in seq], pub=False), nodo="nodo-ronaldo"))["estado"] == "NO_CONCLUYENTE"


def test_7_f_correlaciona_el_fallo_con_el_cierre_marcado():
    t = 1_000_000.0
    nodos = [_n(D)] * 5 + [_n("degradado", fallos=1, ult=t + 30)] + [_n(D)] * 30
    lect = _seq(t, *nodos)
    marca = [{"ts": t + 22, "por": "admin"}]
    v = V.evaluar("F", _r(lect, nodo="nodo-ronaldo", marcas=marca))
    assert v["estado"] == "PASA" and v["procedencia"] == "manual"
    assert V.evaluar("F", _r(lect, nodo="nodo-ronaldo"))["estado"] == "EN_CURSO"               # sin marcar el cierre
    sin_obs = _seq(t, *([_n(D)] * 36))
    assert V.evaluar("F", _r(sin_obs, nodo="nodo-ronaldo", marcas=marca))["estado"] == "NO_CONCLUYENTE"
    tarde = [{"ts": t + 22 - 300, "por": "admin"}]                                              # fallo fuera de la ventana
    lect_larga = _seq(t - 400, *([_n(D)] * 80 + nodos))
    assert V.evaluar("F", _r(lect_larga, nodo="nodo-ronaldo", marcas=tarde))["estado"] == "NO_CONCLUYENTE"
    desc = _seq(t, *([_n(D)] * 5 + [_n("desconectado")] + [_n(D)] * 30))
    assert V.evaluar("F", _r(desc, nodo="nodo-ronaldo", marcas=marca))["estado"] == "FALLA"


def test_8_g_usa_el_arranque_del_proceso_agente():
    hora = 1_000_000.0
    ev = [{"ts": hora + 10, "por": "admin", "texto": "x", "hora_ts": hora}]
    lect = lambda arr: [_l(hora + 300, nodos=[_n(D, arr=arr), _n(D, nid="otro", arr=hora + 30)])]  # noqa: E731
    assert V.evaluar("G", _r(lect(hora + 40), ev, nodo="nodo-ronaldo"))["estado"] == "PASA"
    assert V.evaluar("G", _r(lect(hora - 3600), ev, nodo="nodo-ronaldo"))["estado"] == "NO_CONCLUYENTE"   # ya estaba abierto
    assert V.evaluar("G", _r(lect(None), ev, nodo="nodo-ronaldo"))["estado"] == "NO_CONCLUYENTE"          # NE no lo informa
    assert V.evaluar("G", _r(lect(hora + 40), ev))["estado"] == "SIN_EVIDENCIA"                           # sin nodo elegido


def _nodos2():
    return {"motor_responde": True, "configured": True, "publisher": "activo", "stale": False, "age_s": 1.0,
            "nodes": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}]}


def test_9_intentos_completos_y_almacen_protegido(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rc, "nodos", lambda env=None: _nodos2())
    base = "/api/validaciones-fisicas"
    assert lab.c.post(f"{base}/E/lectura", headers=lab.h, json={}).status_code == 409           # sin nodo elegido
    assert lab.c.post(f"{base}/E/nodo", headers=lab.h, json={"nodo": "zz"}).status_code == 400
    assert lab.c.post(f"{base}/E/nodo", headers=lab.h, json={"nodo": "b"}).status_code == 200
    for _ in range(3):
        assert lab.c.post(f"{base}/E/lectura", headers=lab.h, json={}).status_code == 200
    assert lab.c.post(f"{base}/E/nodo", headers=lab.h, json={"nodo": "a"}).status_code == 409   # no se mezclan nodos
    r = lab.c.post(f"{base}/E/nuevo-intento", headers=lab.h).json()
    import json as _json
    guardado = _json.loads((V._dir() / "intentos" / r["archivo"]).read_text("utf-8"))
    assert len(guardado["lecturas"]) == 3 and guardado["nodo"] == "b"                           # completo, sin recortes
    for ruta in (f"{base}/D/aprobar", f"{base}/D/veredicto"):
        assert lab.c.post(ruta, headers=lab.h, json={"estado": "PASA"}).status_code in (404, 405)
    op = next(iter(lab.ops.values()))
    assert lab.c.get(base, headers=op).status_code == 403
    # archivo dañado: se usa la copia anterior y el dañado se aparta; si no hay copia legible, no se escribe encima
    V._archivo().write_text("{roto", "utf-8")
    assert lab.c.get(base, headers=lab.h).status_code == 200
    V._archivo().write_text("{roto", "utf-8")
    V._archivo().with_suffix(".bak").write_text("{roto", "utf-8")
    assert lab.c.post(f"{base}/E/lectura", headers=lab.h, json={}).status_code == 503
    assert V._archivo().read_text("utf-8") == "{roto"
    # un error al escribir se dice y no se pierde lo anterior
    V._archivo().write_text('{"A": {"lecturas": []}}', "utf-8")
    monkeypatch.setattr(V, "_escribir_atomico", lambda p, d: (_ for _ in ()).throw(PermissionError(13, "denegado")))
    assert lab.c.post(f"{base}/A/lectura", headers=lab.h, json={}).status_code == 503
    assert V._archivo().read_text("utf-8") == '{"A": {"lecturas": []}}'


def test_10_destino_implicito_ocupado_por_otro_portal_no_activa_el_planificador():
    from monitoreo import destino_portal as dp
    ocupado, libre = (lambda: True), (lambda: False)
    assert not dp.revisar({"MONITOREO_ENTORNO": "desarrollo"}, ocupado)["permitido"]     # p. ej. el portal de E14
    assert dp.revisar({"MONITOREO_ENTORNO": "desarrollo"}, libre)["permitido"]           # desarrollo y CI, como siempre
    assert dp.revisar({"MONITOREO_PORTAL_URL": "http://127.0.0.1:18699"}, ocupado)["permitido"]
    assert dp.revisar({"MONITOREO_PORTAL_TOKEN_CONTROL": "x"}, ocupado)["permitido"]   # portal propio (así arranca E14)
    assert dp.revisar({"MONITOREO_ENTORNO": "produccion"}, ocupado)["permitido"]


def test_10_instancia_con_el_portal_de_otra_arranca_sin_planificador(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from monitoreo import destino_portal as dp
    from monitoreo.app import create_app
    from monitoreo.config import settings
    for k in ("MONITOREO_PORTAL_URL", "MONITOREO_PORTAL_TOKEN_CONTROL", "MONITOREO_PORTAL_IMPLICITO"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(dp, "_ocupado", lambda *a, **k: True)
    monkeypatch.setattr(dp.revisar, "__defaults__", (None, lambda: True))
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "admin_password", "clave-de-pruebas-e25-larga")
    app = create_app(f"sqlite:///{(tmp_path / 'm.db').as_posix()}", start_engine=True, seed_demo=False)
    with TestClient(app):
        assert app.state.scheduler is None and app.state.supervisor is None
        assert app.state.destino_portal["motivo"] == "portal_de_otra_instancia"