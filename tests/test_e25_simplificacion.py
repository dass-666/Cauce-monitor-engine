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
def _l(ts, eth=None, wifi=None, tel=None, internet="DISPONIBLE", origen="REAL", nodo=None, pub=True, perdidas=(), momento=None,
       desde=None):
    e = {k: v for k, v in (("ethernet", eth), ("wifi", wifi), ("telefono", tel)) if v}
    x = {"ts": ts, "network_engine": "disponible", "internet": internet, "origen": origen, "enlaces": e,
         "perdidas": list(perdidas), "continuidad": {}, "publicador_al_dia": pub,
         "nodos": [{"id": "nodo-prueba", "disponibilidad": nodo, "desde": desde}] if nodo else []}
    if momento:
        x["momento"] = momento
    return x


D, S = "disponible", "sin_servicio"


def test_sin_nada_no_hay_veredicto_y_lo_simulado_no_demuestra_nada():
    for pid in V.PRUEBAS:
        assert V.evaluar(pid, {"lecturas": [], "evidencias": []})["estado"] == "SIN_EVIDENCIA"
    r = {"lecturas": [_l(0, eth=D, wifi=S, tel=S, origen="SIMULADO"), _l(400, eth=D, wifi=S, tel=S, origen="SIMULADO")], "evidencias": []}
    assert V.evaluar("A", r)["estado"] == "NO_CONCLUYENTE"


def test_a_necesita_dos_lecturas_separadas_y_sin_cortes():
    t = time.time() - 1000
    assert V.evaluar("A", {"lecturas": [_l(t, eth=D, wifi=S, tel=S)], "evidencias": []})["estado"] == "EN_CURSO"
    assert V.evaluar("A", {"lecturas": [_l(t, eth=D, wifi=S, tel=S), _l(t + 60, eth=D, wifi=S, tel=S)], "evidencias": []})["estado"] == "EN_CURSO"
    ok = {"lecturas": [_l(t, eth=D, wifi=S, tel=S), _l(t + 330, eth=D, wifi=S, tel=S)], "evidencias": []}
    assert V.evaluar("A", ok)["estado"] == "PASA"
    wifi_on = {"lecturas": [_l(t, eth=D, wifi=D, tel=S), _l(t + 330, eth=D, wifi=S, tel=S)], "evidencias": []}
    assert V.evaluar("A", wifi_on)["estado"] == "FALLA"
    from datetime import datetime, timezone
    corte = datetime.fromtimestamp(t + 100, timezone.utc).isoformat().replace("+00:00", "Z")
    con_corte = {"lecturas": [_l(t, eth=D, wifi=S, tel=S), _l(t + 330, eth=D, wifi=S, tel=S, perdidas=[{"ts": corte, "clase": "ethernet"}])], "evidencias": []}
    assert V.evaluar("A", con_corte)["estado"] == "FALLA"


def test_b_y_c():
    assert V.evaluar("B", {"lecturas": [_l(1, eth=S, wifi=D, tel=D)], "evidencias": []})["estado"] == "PASA"
    assert V.evaluar("B", {"lecturas": [_l(1, eth=D, wifi=D, tel=D)], "evidencias": []})["estado"] == "FALLA"
    c = [_l(1, wifi=D, tel=D, momento="antes"), _l(2, wifi=S, tel=D, momento="durante"), _l(3, wifi=D, tel=D, momento="despues")]
    assert V.evaluar("C", {"lecturas": c[:2], "evidencias": []})["estado"] == "EN_CURSO"
    assert V.evaluar("C", {"lecturas": c, "evidencias": []})["estado"] == "PASA"
    sin_corte = [c[0], _l(2, wifi=D, tel=D, momento="durante"), c[2]]
    assert V.evaluar("C", {"lecturas": sin_corte, "evidencias": []})["estado"] == "FALLA"
    sin_internet = [c[0], _l(2, wifi=S, tel=D, internet="NO_DISPONIBLE", momento="durante"), c[2]]
    assert V.evaluar("C", {"lecturas": sin_internet, "evidencias": []})["estado"] == "FALLA"


def test_d_solo_con_el_informe_del_servidor():
    ev = lambda texto, j=None: {"ts": 1, "por": "admin", "texto": texto, **({"json": j} if j is not None else {})}  # noqa: E731
    assert V.evaluar("D", {"lecturas": [], "evidencias": [ev("todo bien, confía")]})["estado"] == "NO_CONCLUYENTE"
    assert V.evaluar("D", {"lecturas": [], "evidencias": [ev("BLOQUEADO: Windows pidió excepción y se canceló")]})["estado"] == "BLOQUEADO"
    rep = {"sid": "s", "beats": 600, "gaps": [], "max_gap_s": 2.1, "page_reloads": 0, "source_ips": []}
    assert V.evaluar("D", {"lecturas": [], "evidencias": [ev("{}", rep)]})["estado"] == "PASA"
    assert V.evaluar("D", {"lecturas": [], "evidencias": [ev("{}", {**rep, "page_reloads": 1})]})["estado"] == "FALLA"
    assert V.evaluar("D", {"lecturas": [], "evidencias": [ev("{}", rep), ev("{}", {"writes": {"k1": 1, "k2": 2}})]})["estado"] == "FALLA"


def test_e_y_f_exigen_publicador_al_dia_y_la_secuencia():
    seq = lambda *e, pub=True: [_l(i * 5, nodo=x, pub=pub) for i, x in enumerate(e)]  # noqa: E731
    assert V.evaluar("E", {"lecturas": seq(D, "degradado", "desconectado", "recuperando", "recuperado"), "evidencias": []})["estado"] == "PASA"
    assert V.evaluar("E", {"lecturas": seq(D, "degradado", "desconectado"), "evidencias": []})["estado"] == "EN_CURSO"
    assert V.evaluar("E", {"lecturas": seq(D, "desconectado", D, pub=False), "evidencias": []})["estado"] == "NO_CONCLUYENTE"
    assert V.evaluar("F", {"lecturas": seq(D, "degradado", D), "evidencias": []})["estado"] == "PASA"
    assert V.evaluar("F", {"lecturas": seq(D, "degradado", "desconectado", D), "evidencias": []})["estado"] == "FALLA"
    assert V.evaluar("F", {"lecturas": seq(D, D, D), "evidencias": []})["estado"] == "EN_CURSO"


def test_g_hora_de_inicio_de_sesion_y_lectura_posterior():
    hora = 1_000_000.0
    ev = [{"ts": hora + 10, "por": "admin", "texto": "x", "hora_ts": hora}]
    assert V.evaluar("G", {"lecturas": [], "evidencias": ev})["estado"] == "EN_CURSO"
    assert V.evaluar("G", {"lecturas": [_l(hora + 300, nodo=D, desde=hora + 40)], "evidencias": ev})["estado"] == "PASA"
    assert V.evaluar("G", {"lecturas": [_l(hora + 300, nodo=D, desde=hora - 3600)], "evidencias": ev})["estado"] == "NO_CONCLUYENTE"
    assert V.evaluar("G", {"lecturas": [_l(hora + 300, nodo="desconectado", desde=None)], "evidencias": ev})["estado"] == "FALLA"


# ------------------------------------------------------------------ API: solo administradores, sin aprobación manual
def test_api_lista_lee_y_guarda_evidencias_sin_forma_de_aprobar_a_mano(lab, forms, monkeypatch):  # noqa: F811
    monkeypatch.setattr(rc, "nodos", lambda env=None: _nodos())
    d = lab.c.get("/api/validaciones-fisicas", headers=lab.h).json()
    assert [p["id"] for p in d["pruebas"]] == list("ABCDEFG")
    assert {p["veredicto"]["estado"] for p in d["pruebas"]} == {"SIN_EVIDENCIA"}
    r = lab.c.post("/api/validaciones-fisicas/A/lectura", headers=lab.h, json={})
    assert r.status_code == 200, r.text
    assert r.json()["lectura"]["network_engine"] == "no_configurado" and r.json()["veredicto"]["estado"] != "PASA"
    assert lab.c.post("/api/validaciones-fisicas/C/lectura", headers=lab.h, json={"momento": "luego"}).status_code == 400
    assert lab.c.post("/api/validaciones-fisicas/A/evidencia", headers=lab.h, json={"texto": "pasa"}).status_code == 400
    assert lab.c.post("/api/validaciones-fisicas/G/evidencia", headers=lab.h, json={"texto": "ayer"}).status_code == 400
    rep = '{"sid":"s","beats":10,"max_gap_s":1,"page_reloads":0}'
    assert lab.c.post("/api/validaciones-fisicas/D/evidencia", headers=lab.h, json={"texto": rep}).json()["veredicto"]["estado"] == "PASA"
    for ruta in ("/api/validaciones-fisicas/D/aprobar", "/api/validaciones-fisicas/D/veredicto"):
        assert lab.c.post(ruta, headers=lab.h, json={"estado": "PASA"}).status_code in (404, 405)
    op = next(iter(lab.ops.values()))
    assert lab.c.get("/api/validaciones-fisicas", headers=op).status_code == 403
    assert lab.c.post("/api/validaciones-fisicas/D/nuevo-intento", headers=lab.h).json()["ok"]
    d = lab.c.get("/api/validaciones-fisicas", headers=lab.h).json()
    dd = next(p for p in d["pruebas"] if p["id"] == "D")
    assert dd["veredicto"]["estado"] == "SIN_EVIDENCIA" and dd["intentos"] == 1      # apartado, no borrado
