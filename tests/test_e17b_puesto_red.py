"""E17b · Puesto Forms aislado ↔ Network Engine: credencial propia y temporal del puesto, revocación al cerrar, y envíos a
internet solo con la red medida, real y estable. Network Engine se sustituye por dobles (sin red ni procesos)."""
from __future__ import annotations

import json

import pytest

from monitoreo.autorrelleno import puesto_forms as pf
from monitoreo.autorrelleno import puesto_seguro as ps
from monitoreo.red_lectura import emisor as em

from .test_e14_puesto_seguro import _esperar, puesto  # noqa: F401  (fixture)


class EmisorFalso:
    def __init__(self, falla: bool = False):
        self.emitidas, self.revocadas, self.falla = [], [], falla

    def issue(self, name, ttl_s):
        if self.falla:
            raise RuntimeError("motor caído")
        self.emitidas.append({"name": name, "ttl_s": ttl_s})
        return {"id": "ab12cd34", "name": name, "scope": "session", "token": "cr1.ab12cd34.secreto-de-prueba-xxxxxxxx",
                "expires_at": 9999999999.0}

    def revoke(self, tid):
        self.revocadas.append(tid)
        return {"id": tid}

    def issued(self):
        return [{"id": "ab12cd34", "revoked_at": None}, {"id": "ffff0000", "revoked_at": 1.0}]


@pytest.fixture
def emisor(puesto, monkeypatch, tmp_path):  # noqa: F811
    f = EmisorFalso()
    monkeypatch.setattr(em, "cliente_emisor", lambda env: f)
    puesto.env[em.EMISOR_ENV] = str(tmp_path / "monitor-emisor.token")
    puesto.env["MONITOREO_NETWORK_PUERTO"] = "9380"
    return f


def test_el_puesto_recibe_su_credencial_temporal_y_se_revoca_al_cerrar(puesto, emisor, tmp_path):  # noqa: F811
    # el archivo de entorno de Forms NO puede imponer otra credencial del motor
    extra = json.loads(open(puesto.env[ps.VARIABLE_ENV], encoding="utf-8").read())
    extra["CAUCE_NE_SESSION_TOKEN_FILE"] = "C:/inyectada.token"
    open(puesto.env[ps.VARIABLE_ENV], "w", encoding="utf-8").write(json.dumps(extra))
    ps.arrancar(None, "admin", puesto.env, esperar_s=5)
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.ACTIVO)
    env_forms = puesto.lz.llamadas[0]["env"]
    archivo = tmp_path / "trabajo" / em.ARCHIVO_PUESTO
    assert env_forms["CAUCE_NE_SESSION_TOKEN_FILE"] == str(archivo)
    assert env_forms["CAUCE_NE_PORT"] == "9380"
    assert archivo.read_bytes() == em.MAGIC_PLANO + b"cr1.ab12cd34.secreto-de-prueba-xxxxxxxx"   # formato que Forms lee
    assert emisor.emitidas[0]["name"].startswith("puesto-") and emisor.emitidas[0]["ttl_s"] <= 25 * 3600
    e = ps.estado(puesto.env)
    assert e["red"]["credencial"] == "entregada" and "secreto" not in json.dumps(e)
    ps.detener(10)
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.DETENIDO)
    assert emisor.revocadas == ["ab12cd34"] and not archivo.exists()
    assert ps.estado(puesto.env)["ultimo_fin"]["credencial_red_revocada"] is True


def test_si_forms_muere_tambien_se_revoca(puesto, emisor, tmp_path):  # noqa: F811
    ps.arrancar(None, "admin", puesto.env, esperar_s=5)
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.ACTIVO)
    puesto.lz.morir()
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.DETENIDO)
    assert emisor.revocadas == ["ab12cd34"] and not (tmp_path / "trabajo" / em.ARCHIVO_PUESTO).exists()


def test_sin_emisor_forms_arranca_como_antes(puesto):  # noqa: F811
    ps.arrancar(None, "admin", puesto.env, esperar_s=5)
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.ACTIVO)
    assert "CAUCE_NE_SESSION_TOKEN_FILE" not in puesto.lz.llamadas[0]["env"]
    assert ps.estado(puesto.env)["red"] == {"credencial": "no_configurada"}


def test_si_el_motor_no_emite_forms_arranca_sin_credencial_y_se_dice(puesto, emisor):  # noqa: F811
    emisor.falla = True
    ps.arrancar(None, "admin", puesto.env, esperar_s=5)
    assert _esperar(lambda: ps.estado(puesto.env)["estado"] == ps.ACTIVO)
    assert "CAUCE_NE_SESSION_TOKEN_FILE" not in puesto.lz.llamadas[0]["env"]
    assert ps.estado(puesto.env)["red"]["credencial"] == "no_entregada"


def test_al_arrancar_monitor_revoca_credenciales_que_quedaron(puesto, emisor):  # noqa: F811
    ps.al_arrancar(puesto.env)
    assert emisor.revocadas == ["ab12cd34"]          # la ya revocada no se toca


# ------------------------------------------------------------------------------------------- red fiable para enviar
@pytest.mark.parametrize("url,esperado", [("http://127.0.0.1:9370/cita", False), ("http://localhost:8200/x", False),
                                          ("https://citas.ejemplo.gob/reserva", True), (None, True), ("", True)])
def test_que_depende_de_internet(url, esperado):
    assert em.depende_de_internet(url) is esperado


class _Lector:
    def __init__(self, v):
        self.v = v

    def connectivity(self):
        if isinstance(self.v, Exception):
            raise self.v
        return self.v


def _con(monkeypatch, v):
    class CC:
        class CauceReadClient:
            @staticmethod
            def from_token_file(ruta, port, timeout):
                return _Lector(v)
    monkeypatch.setattr(em, "_importar", lambda env: CC)
    return em.red_para_enviar({"MONITOREO_NETWORK_TOKEN_FILE": "x"})


def _v(modo="real", estado="usable", fase="estable", permitido=True):
    return {"engine": {"mode": modo}, "state": estado,
            "recovery": {"phase": fase, "unsafe_operations_allowed": permitido, "stable_in_s": 12.0}}


def test_red_fiable_solo_real_utilizable_y_estable(monkeypatch):
    assert _con(monkeypatch, _v())[0] is True
    assert _con(monkeypatch, _v(estado="degraded"))[0] is True
    ok, motivo, _ = _con(monkeypatch, _v(modo="simulated"))
    assert not ok and "SIMULADAS" in motivo
    assert not _con(monkeypatch, _v(estado="unknown"))[0]
    assert not _con(monkeypatch, _v(estado="unavailable"))[0]
    ok, motivo, _ = _con(monkeypatch, _v(fase="estabilizando", permitido=False))
    assert not ok and "recuperando" in motivo and "12" in motivo
    assert not _con(monkeypatch, {"engine": {"mode": "real"}, "state": "usable"})[0]      # motor sin «recovery»
    assert not _con(monkeypatch, OSError("no responde"))[0]                               # sin información ≠ hay red
    assert not em.red_para_enviar({})[0]                                                    # sin configurar


def test_envio_a_internet_bloqueado_sin_red_fiable_y_local_permitido(monkeypatch):
    monkeypatch.setattr(ps, "exigido", lambda env=None: True)
    monkeypatch.setattr(em, "red_para_enviar", lambda env: (False, "La red se está recuperando de un corte.", {}))
    monkeypatch.setattr(pf, "_url_perfil", lambda perfil: "https://citas.ejemplo.gob/reserva")
    with pytest.raises(pf.Negado) as e:
        pf._exigir_red_fiable("cita_externa")
    assert e.value.codigo == "RED_NO_FIABLE" and e.value.status == 409 and "No se ha enviado nada" in e.value.mensaje
    monkeypatch.setattr(pf, "_url_perfil", lambda perfil: "http://127.0.0.1:9370/cita")
    pf._exigir_red_fiable("cita_lab")                    # portal local: no depende de internet
    monkeypatch.setattr(ps, "exigido", lambda env=None: False)
    monkeypatch.setattr(pf, "_url_perfil", lambda perfil: "https://citas.ejemplo.gob/reserva")
    pf._exigir_red_fiable("cita_externa")                # sin el puesto aislado: fuera de esta integración, sin cambios
