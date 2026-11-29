"""E14 · Puesto Forms aislado: la puerta de seguridad conectada al lanzamiento operativo (autorrelleno/puesto_seguro.py).

Aquí se sustituyen SOLO las piezas que necesitan la máquina real (la puerta firmada, el lanzador como otra cuenta, la
lista de procesos de la cuenta); el proxy de salida es el de verdad. Se comprueba el orden y los cierres:
puerta cerrada → nada arranca; arranque → proxy + credencial temporal solo en el entorno de Forms; identidad de quien
escucha; cierre por cualquier causa → credencial revocada, proxy detenido y limpieza de la cuenta; duplicados; firma
que deja de valer con el puesto abierto. Lo que NO demuestran: el aislamiento real de la MSI (eso lo hace la prueba
física `prueba_puesto_seguro_e14.py` en la máquina y la firma de una persona)."""
from __future__ import annotations

import base64
import json
import socket
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from monitoreo.autorrelleno import aislamiento_lab as al
from monitoreo.autorrelleno import puesto_forms as pf
from monitoreo.autorrelleno import puesto_seguro as ps
from monitoreo.autorrelleno.lanzador_lab import ResultadoLanzamiento
from monitoreo.conector import aislamiento as ai
from monitoreo.models import AuditLog

from .test_captura_dia import lab as _lab_dia  # noqa: F401
from .test_consentimiento_v22 import crear, lab as _lab_c, portal  # noqa: F401  (fixtures)
from .test_e12_forms_puesto import forms  # noqa: F401


def _libre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LanzadorFalso:
    """Hace de Forms lanzado como la cuenta: escucha en el puerto pedido hasta que lo cancelan (o `morir()`)."""

    def __init__(self):
        self.llamadas: list[dict] = []
        self._fin = threading.Event()
        self.estado_final = "CANCELADO"
        self.escuchar = True

    def cancelar(self):
        self._fin.set()

    def morir(self):
        self.estado_final = "TERMINO"
        self._fin.set()

    def lanzar(self, comando, *, entrada="", cwd=None, env=None, plazo_s=60.0):
        self.llamadas.append({"comando": list(comando), "cwd": cwd, "env": dict(env or {}), "plazo_s": plazo_s})
        puerto = int(comando[comando.index("--port") + 1])
        srv = socket.socket()
        if self.escuchar:
            srv.bind(("127.0.0.1", puerto))
            srv.listen(1)
        try:
            self._fin.wait(30)
        finally:
            srv.close()
        return ResultadoLanzamiento(self.estado_final, 0 if self.estado_final == "TERMINO" else 1, "", "", 0.1,
                                    self.estado_final != "TERMINO", 2, [])


@pytest.fixture
def puesto(tmp_path, monkeypatch):
    ps.reiniciar_para_pruebas()
    lz = LanzadorFalso()
    estado = {"puerta": (True, "AISLADO: resultado firmado por Persona Ficticia y comprobación activa superada"),
              "identidad": True, "limpiezas": 0, "fabricas": 0, "restos": 0}
    puerto = _libre()
    extra = tmp_path / "forms_env.json"
    extra.write_text(json.dumps({"CAUCE_FORMS_DATA_DIR": "C:/trabajo/forms/estado", "PLAYWRIGHT_BROWSERS_PATH": "C:/nav",
                                 "CAUCE_FORMS_AUTOMATICA": "1", "CAUCE_PROXY_CLAVE": "inyectada", "MONITOREO_DB_URL": "x",
                                 "PATH": "C:/malo"}), "utf-8")
    dominios = tmp_path / "dominios.json"
    dominios.write_text(json.dumps(["ejemplo-autorizado.test"]), "utf-8")
    env = {ps.VARIABLE: "1", ps.VARIABLE_PUERTO: str(puerto), ps.VARIABLE_ENV: str(extra), ps.VARIABLE_PROXY_PUERTO: "0",
           ps.VARIABLE_PROXY_DOMINIOS: str(dominios), ai.VARIABLE_PYTHON: "python-de-forms", ai.VARIABLE_FORMS: "carpeta-forms",
           "MONITOREO_ADMIN_PASSWORD": "no-debe-viajar"}

    def fabrica(cfg):
        estado["fabricas"] += 1
        return lz

    def limpiar(cuenta, espera_s=5.0):
        estado["limpiezas"] += 1
        return estado["restos"]

    def escucha(p, cuenta):
        with socket.socket() as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return None
        return estado["identidad"]

    monkeypatch.setattr(ps, "_puede_lanzar", lambda e: estado["puerta"])
    monkeypatch.setattr(ps, "_fabrica", fabrica)
    monkeypatch.setattr(ps, "_limpiar", limpiar)
    monkeypatch.setattr(ps, "escucha_de_la_cuenta", escucha)
    monkeypatch.setattr(ps, "estado_firma", lambda e=None, ahora=None: {"configurada": True, "valida": True, "fallos": []})
    monkeypatch.setattr(al, "leer_config", lambda e: al.ConfigAislamiento("cauce_conector", tmp_path / "trabajo"))
    yield type("P", (), {"env": env, "lz": lz, "estado": estado, "puerto": puerto})
    ps.reiniciar_para_pruebas()


def _esperar(cond, t=10.0):
    fin = time.monotonic() + t
    while time.monotonic() < fin:
        if cond():
            return True
        time.sleep(0.05)
    return False


def _connect(puerto: int, destino: str, clave: str | None) -> int:
    with socket.create_connection(("127.0.0.1", puerto), timeout=5) as s:
        h = f"CONNECT {destino} HTTP/1.1\r\nHost: {destino}\r\n"
        if clave:
            h += "Proxy-Authorization: Basic " + base64.b64encode(f"cauce:{clave}".encode()).decode() + "\r\n"
        s.sendall((h + "\r\n").encode())
        return int(s.recv(4096).split(b" ")[1])


# ------------------------------------------------------------------------------------------- la puerta
def test_puerta_cerrada_no_arranca_nada(puesto):
    puesto.estado["puerta"] = (False, "BLOQUEADO: resultado de aislamiento no válido: RESULTADO_VENCIDO")
    r = ps.arrancar(None, "admin", puesto.env, esperar_s=5)
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.DETENIDO)
    e = ps.estado(puesto.env)
    assert e["ultimo_fin"]["motivo"] == "PUERTA_CERRADA" and "RESULTADO_VENCIDO" in e["ultimo_fin"]["puerta"], (r, e)
    assert puesto.estado["fabricas"] == 0 and puesto.lz.llamadas == []        # ni lanzador ni Forms
    assert e["proxy"]["activo"] is False and e["ultimo_fin"]["credencial_revocada"] is False
    assert not ps.activo()


@pytest.mark.parametrize("motivo", ["BLOQUEADO: resultado de aislamiento no válido: FIRMA_NO_VALIDA",
                                    "BLOQUEADO: la comprobación activa falló (AISLAMIENTO_NO_VERIFICADO: PRIVADA_LEGIBLE:base)",
                                    "BLOQUEADO: la cuenta configurada no es la cuenta del resultado firmado"])
def test_firma_invalida_permisos_ampliados_u_otra_cuenta_bloquean(puesto, motivo):
    puesto.estado["puerta"] = (False, motivo)
    ps.arrancar(None, "admin", puesto.env, esperar_s=5)
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.DETENIDO)
    assert ps.estado(puesto.env)["puerta"] == motivo and puesto.lz.llamadas == []


# ------------------------------------------------------------------------------------------- arranque y cierre
def test_arranque_con_proxy_credencial_temporal_y_entorno_limpio(puesto):
    e = ps.arrancar(None, "admin", puesto.env, esperar_s=10)
    assert e["estado"] == ps.ACTIVO and ps.activo(), e
    ll = puesto.lz.llamadas[0]
    assert ll["comando"] == ["python-de-forms", "-m", "cauce_form_connector.web.app", "--port", str(puesto.puerto), "--no-open"]
    assert ll["cwd"] == "carpeta-forms"
    env = ll["env"]
    assert not any(k.startswith("MONITOREO_") for k in env)                      # nada de Monitor viaja a Forms
    assert env["CAUCE_FORMS_DATA_DIR"] == "C:/trabajo/forms/estado" and env["PLAYWRIGHT_BROWSERS_PATH"] == "C:/nav"
    assert "CAUCE_FORMS_AUTOMATICA" not in env and "PATH" not in env             # la automática no se activa desde el archivo
    assert len(env["CAUCE_MONITOR_SECRETO"]) >= 32 and ps.secreto_sesion() == env["CAUCE_MONITOR_SECRETO"]
    assert env["CAUCE_MONITOR_SECRETO"] not in json.dumps(ps.estado(puesto.env))
    assert len(env["CAUCE_FORMS_SESION"]) >= 24 and env["CAUCE_FORMS_SESION"] not in json.dumps(ps.estado(puesto.env))
    assert ps.url_interfaz() == f"http://127.0.0.1:{puesto.puerto}/#sesion={env['CAUCE_FORMS_SESION']}"
    assert env["CAUCE_PROXY_CLAVE"] != "inyectada" and len(env["CAUCE_PROXY_CLAVE"]) >= 32
    assert env["USERPROFILE"] == env["HOME"] and "trabajo" in env["HOME"]        # perfil en la carpeta de trabajo
    px = e["proxy"]
    assert px["activo"] and env["CAUCE_PROXY_URL"] == f"http://127.0.0.1:{px['puerto']}"
    assert px["dominios"] == ["ejemplo-autorizado.test"]
    # la credencial de ESTA sesión vale en el proxy (403 por dominio, no 407); sin ella o inventada: 407
    assert _connect(px["puerto"], "no-autorizado.test:443", env["CAUCE_PROXY_CLAVE"]) == 403
    assert _connect(px["puerto"], "no-autorizado.test:443", None) == 407
    assert _connect(px["puerto"], "no-autorizado.test:443", "x" * 43) == 407
    # la clave no aparece en el estado que ve la pantalla
    assert env["CAUCE_PROXY_CLAVE"] not in json.dumps(ps.estado(puesto.env))
    antes = puesto.estado["limpiezas"]
    fin = ps.detener()
    assert fin["estado"] == ps.DETENIDO and not ps.activo() and ps.secreto_sesion() is None and ps.url_interfaz() is None
    uf = fin["ultimo_fin"]
    assert uf["motivo"] == "DETENIDO_POR_USUARIO" and uf["credencial_revocada"] is True and uf["procesos_restantes"] == 0
    assert puesto.estado["limpiezas"] == antes + 1                               # limpieza de la cuenta al cerrar
    with pytest.raises(OSError):                                                 # el proxy ya no escucha
        _connect(px["puerto"], "no-autorizado.test:443", env["CAUCE_PROXY_CLAVE"])


def test_no_hay_dos_puestos_a_la_vez(puesto):
    ps.arrancar(None, "admin", puesto.env, esperar_s=10)
    with pytest.raises(ps.Negado) as ei:
        ps.arrancar(None, "admin", puesto.env)
    assert ei.value.codigo == "YA_ACTIVO" and puesto.estado["fabricas"] == 1


def test_puerto_de_forms_ocupado_no_lanza(puesto):
    with socket.socket() as otro:
        otro.bind(("127.0.0.1", puesto.puerto))
        otro.listen(1)
        ps.arrancar(None, "admin", puesto.env, esperar_s=5)
        assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.DETENIDO)
    assert ps.estado(puesto.env)["ultimo_fin"]["motivo"] == "PUERTO_OCUPADO" and puesto.lz.llamadas == []


def test_si_el_proxy_no_arranca_no_se_lanza_forms(puesto):
    with socket.socket() as otro:
        otro.bind(("127.0.0.1", 0))
        otro.listen(1)
        env = dict(puesto.env, **{ps.VARIABLE_PROXY_PUERTO: str(otro.getsockname()[1])})
        ps.arrancar(None, "admin", env, esperar_s=5)
        assert _esperar(lambda: ps.estado(env)["estado"] == ps.DETENIDO)
    assert ps.estado(env)["ultimo_fin"]["motivo"] == "PROXY_NO_ARRANCA" and puesto.lz.llamadas == []


def test_quien_escucha_no_es_la_cuenta_se_cancela_y_se_revoca(puesto):
    puesto.estado["identidad"] = False
    ps.arrancar(None, "admin", puesto.env, esperar_s=10)
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.DETENIDO)
    uf = ps.estado(puesto.env)["ultimo_fin"]
    assert uf["motivo"] == "IDENTIDAD_NO_VERIFICADA" and uf["credencial_revocada"] is True
    assert not ps.activo()


def test_forms_que_no_llega_a_escuchar_se_cierra(puesto, monkeypatch):
    monkeypatch.setattr(ps, "ESPERA_PUERTO_S", 0.6)
    puesto.lz.escuchar = False
    ps.arrancar(None, "admin", puesto.env, esperar_s=10)
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.DETENIDO)
    assert ps.estado(puesto.env)["ultimo_fin"]["motivo"] == "FORMS_NO_ARRANCO"


def test_si_forms_muere_se_revoca_y_se_para_el_proxy(puesto):
    e = ps.arrancar(None, "admin", puesto.env, esperar_s=10)
    puerto_proxy = e["proxy"]["puerto"]
    clave = puesto.lz.llamadas[0]["env"]["CAUCE_PROXY_CLAVE"]
    puesto.lz.morir()
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.DETENIDO)
    uf = ps.estado(puesto.env)["ultimo_fin"]
    assert uf["motivo"] == "FORMS_TERMINO" and uf["credencial_revocada"] is True
    with pytest.raises(OSError):
        _connect(puerto_proxy, "no-autorizado.test:443", clave)


def test_firma_que_deja_de_valer_con_el_puesto_abierto_lo_cierra(puesto, monkeypatch):
    monkeypatch.setattr(ps, "PERIODO_VIGILANCIA_S", 0.2)
    ps.arrancar(None, "admin", puesto.env, esperar_s=10)
    assert ps.activo()
    monkeypatch.setattr(ps, "estado_firma", lambda e=None, ahora=None: {"configurada": True, "valida": False,
                                                                        "fallos": ["RESULTADO_VENCIDO"]})
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.DETENIDO)
    assert ps.estado(puesto.env)["ultimo_fin"]["motivo"] == "FIRMA_DEJO_DE_VALER:RESULTADO_VENCIDO"


def test_restos_de_la_cuenta_quedan_anotados(puesto):
    ps.arrancar(None, "admin", puesto.env, esperar_s=10)
    puesto.estado["restos"] = 2
    assert ps.detener()["ultimo_fin"]["procesos_restantes"] == 2


def test_apagar_monitor_cierra_el_puesto(puesto):
    ps.arrancar(None, "admin", puesto.env, esperar_s=10)
    ps.apagar()
    assert ps.estado(puesto.env)["ultimo_fin"]["motivo"] == "MONITOR_SE_APAGA"


def test_al_arrancar_monitor_limpia_la_cuenta_solo_con_el_modo_exigido(puesto):
    assert ps.al_arrancar({}) is None and puesto.estado["limpiezas"] == 0
    assert ps.al_arrancar(puesto.env) == 0 and puesto.estado["limpiezas"] == 1


# ------------------------------------------------------------------------------------------- vigencia de la firma
CLAVE = b"k" * 32


def _firmado(**cambios):
    r = {"veredicto": ai.VEREDICTO_OK, "fallos": [], "A10": {"ok": True}, "A11": {"ok": True},
         "cuenta_operativa": "cauce_conector", "firmado_por": "Persona Ficticia", "version": 1,
         "firmado_en": datetime.now(timezone.utc).isoformat()}
    r.update(cambios)
    r["firma"] = ai.firma(r, CLAVE)
    return r


def test_estado_de_la_firma_sin_sonda(tmp_path, monkeypatch):
    monkeypatch.setattr(ai, "leer_clave_firma", lambda ruta: CLAVE)
    f = tmp_path / "firmado.json"
    env = {ai.VARIABLE_RESULTADO: str(f), ai.VARIABLE_FIRMA: str(tmp_path / "clave")}
    assert ps.estado_firma({})["fallos"] == ["SIN_CONFIGURAR"]
    assert ps.estado_firma(env)["valida"] is False                                # no existe el archivo
    f.write_text(json.dumps(_firmado()), "utf-8")
    e = ps.estado_firma(env)
    assert e["valida"] and e["firmado_por"] == "Persona Ficticia" and e["dias_restantes"] in (29, 30), e
    hace = (datetime.now(timezone.utc) - timedelta(days=31)).isoformat()
    f.write_text(json.dumps(_firmado(firmado_en=hace)), "utf-8")
    e = ps.estado_firma(env)
    assert not e["valida"] and e["fallos"] == ["RESULTADO_VENCIDO"] and e["dias_restantes"] == 0
    manipulado = dict(_firmado(), firmado_por="Otra persona")
    f.write_text(json.dumps(manipulado), "utf-8")
    e = ps.estado_firma(env)
    assert e == {"configurada": True, "valida": False, "fallos": ["FIRMA_NO_VALIDA"]}   # ni el nombre: no es fiable


# ------------------------------------------------------------------------------------------- Monitor → Forms
@pytest.fixture
def lab(_lab_c):
    return _lab_c


def test_con_el_modo_exigido_ningun_dato_sale_hacia_un_forms_no_aislado(lab, forms, puesto, monkeypatch):  # noqa: F811
    monkeypatch.setenv(ps.VARIABLE, "1")
    monkeypatch.setenv(ps.VARIABLE_PUERTO, forms.url.rsplit(":", 1)[1])
    e = crear(lab)
    r = lab.c.post(f"/api/expedientes/{e['id']}/forms-puesto/preparar", headers=lab.h, json={"perfil": "tramite_lab"})
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "PUESTO_NO_AISLADO", r.text
    assert forms.recibido == []                                                 # ni siquiera la consulta del perfil
    d = lab.c.get("/api/forms-puesto", headers=lab.h).json()
    assert d["disponible"] is False and d["aislado"] == {"exigido": True, "activo": False}
    # con el puesto ACTIVO pero en OTRO puerto, tampoco
    monkeypatch.setattr(ps, "activo", lambda: True)
    monkeypatch.setenv(ps.VARIABLE_PUERTO, "1999")
    r = lab.c.post(f"/api/expedientes/{e['id']}/forms-puesto/preparar", headers=lab.h, json={"perfil": "tramite_lab"})
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "PUESTO_NO_AISLADO" and forms.recibido == []
    # activo y en su puerto: viaja
    monkeypatch.setenv(ps.VARIABLE_PUERTO, forms.url.rsplit(":", 1)[1])
    r = lab.c.post(f"/api/expedientes/{e['id']}/forms-puesto/preparar", headers=lab.h, json={"perfil": "tramite_lab"})
    assert r.status_code == 200 and len(forms.recibido) == 1, r.text


def test_api_solo_un_administrador_abre_o_cierra_y_queda_auditado(lab, puesto, monkeypatch):
    for k, v in puesto.env.items():
        monkeypatch.setenv(k, v)
    op = next(iter(lab.ops.values()))
    assert lab.c.post("/api/forms-puesto/seguro/arrancar", headers=op).status_code == 403
    assert lab.c.post("/api/forms-puesto/seguro/detener", headers=op).status_code == 403
    assert lab.c.get("/api/forms-puesto/seguro").status_code == 401
    r = lab.c.post("/api/forms-puesto/seguro/arrancar", headers=lab.h)
    assert r.status_code == 200, r.text
    assert _esperar(lambda: lab.c.get("/api/forms-puesto/seguro", headers=lab.h).json()["estado"] == ps.ACTIVO)
    assert lab.c.post("/api/forms-puesto/seguro/arrancar", headers=lab.h).status_code == 409
    assert lab.c.post("/api/forms-puesto/seguro/abrir").status_code == 401
    u = lab.c.post("/api/forms-puesto/seguro/abrir", headers=op).json()["url"]      # el operador trabaja en Forms
    assert u.startswith(f"http://127.0.0.1:{puesto.puerto}/#sesion=") and len(u.split("#sesion=")[1]) >= 24
    d = lab.c.post("/api/forms-puesto/seguro/detener", headers=lab.h).json()
    assert d["estado"] == ps.DETENIDO and d["ultimo_fin"]["motivo"] == "DETENIDO_POR_USUARIO"
    with lab.db.session() as s:
        au = s.scalars(select(AuditLog).where(AuditLog.action == "puesto_seguro_detenido")).all()
    assert len(au) == 1 and au[0].username == "admin" and au[0].detail["credencial_revocada"] is True
    assert "CAUCE_PROXY_CLAVE" not in json.dumps(au[0].detail)
    assert lab.c.post("/api/forms-puesto/seguro/abrir", headers=lab.h).status_code == 409   # cerrado: no hay dirección
    with lab.db.session() as s:
        ab = s.scalars(select(AuditLog).where(AuditLog.action == "puesto_seguro_interfaz_abierta")).all()
    assert len(ab) == 1 and "sesion" not in json.dumps(ab[0].detail)
