"""E13 · `puede_lanzar()` con comprobación ACTIVA (especificación de aislamiento §5).

Sin la máquina real no se puede ejecutar la sonda como otra cuenta: aquí se sustituye SOLO la sonda (`verificar_ahora`)
para comprobar la lógica de las tres puertas. En Windows la clave de firma usa DPAPI real; en Linux se omite ese caso.
Lo que estas pruebas NO demuestran: que la MSI esté aislada (eso lo demuestran A1–A11 en la MSI y la firma de Diego)."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from monitoreo.autorrelleno import aislamiento_lab as al
from monitoreo.conector import aislamiento as ai

CLAVE = b"k" * 32
RESULTADO = {"veredicto": ai.VEREDICTO_OK, "fallos": [], "A10": {"ok": True}, "A11": {"ok": True},
             "cuenta_prueba": "cauce_conector_t", "cuenta_operativa": "cauce_conector", "fuente_sha256": "0" * 64,
             "firmado_por": "Persona Ficticia", "version": 1}


def firmado(**cambios):
    r = dict(RESULTADO, firmado_en=datetime.now(timezone.utc).isoformat())
    r.update(cambios)
    r["firma"] = ai.firma(r, CLAVE)
    return r


def test_sin_configurar_sigue_bloqueado_con_el_motivo_de_siempre():
    ok, motivo = ai.puede_lanzar({})
    assert ok is False and motivo == ai.BASE


@pytest.mark.parametrize("caso,esperado", [
    (lambda: dict(firmado(), firmado_por="Otra persona"), "FIRMA_NO_VALIDA"),           # manipulado tras firmar
    (lambda: firmado(veredicto="FALLA"), "PRUEBAS_A1_A11_NO_SUPERADAS"),
    (lambda: firmado(fallos=["A3"]), "PRUEBAS_A1_A11_NO_SUPERADAS"),
    (lambda: firmado(A11=None), "FALTAN_A10_A11"),
    (lambda: firmado(firmado_por=" "), "SIN_FIRMANTE"),
    (lambda: firmado(firmado_en=(datetime.now(timezone.utc) - timedelta(days=31)).isoformat()), "RESULTADO_VENCIDO"),
])
def test_resultado_no_valido(caso, esperado):
    r = caso()
    if "firmado_en" in r and esperado == "RESULTADO_VENCIDO":
        r["firma"] = ai.firma(r, CLAVE)
    assert esperado in ai.comprobar_resultado(r, CLAVE)


def test_resultado_valido_sin_fallos():
    assert ai.comprobar_resultado(firmado(), CLAVE) == []
    assert ai.comprobar_resultado(firmado(), b"otra" * 8) == ["FIRMA_NO_VALIDA"]   # la clave de la cuenta del conector no sirve


@pytest.fixture
def entorno(tmp_path, monkeypatch):
    if sys.platform != "win32":
        pytest.skip("la clave de firma y la de la cuenta usan DPAPI (Windows)")
    clave_firma = tmp_path / "firma.dpapi"
    clave_firma.write_bytes(al._dpapi(CLAVE, True))
    clave_cuenta = tmp_path / "cuenta.dpapi"
    clave_cuenta.write_bytes(al.proteger_clave("ficticia"))
    res = tmp_path / "aislamiento_firmado.json"
    res.write_text(json.dumps(firmado()), "utf-8")
    env = {ai.VARIABLE_RESULTADO: str(res), ai.VARIABLE_FIRMA: str(clave_firma), al.VARIABLE_MODO: al.MODO_CUENTA,
           al.VARIABLE_CUENTA: "cauce_conector", al.VARIABLE_TRABAJO: str(tmp_path / "trabajo"),
           al.VARIABLE_CLAVE: str(clave_cuenta), al.VARIABLE_RED: "1.1.1.1:443"}
    return env, res


def test_todo_en_regla_y_sonda_denegada_desbloquea(entorno):
    env, _ = entorno
    llamadas = []
    ok, motivo = ai.puede_lanzar(env, verificar_ahora=lambda *a: llamadas.append(a) or {"ok": True})
    assert ok is True and "AISLADO" in motivo and len(llamadas) == 1


def test_si_se_amplian_los_permisos_de_la_cuenta_vuelve_el_bloqueo(entorno):
    """La regresión de la especificación: la sonda ve la base legible → False aunque la firma siga vigente."""
    env, _ = entorno

    def sonda_con_permisos_ampliados(*a):
        raise al.ErrorAislamiento("AISLAMIENTO_NO_VERIFICADO", "x", informe={"ok": False, "fallos": ["base:PERMITIDO"]})
    ok, motivo = ai.puede_lanzar(env, verificar_ahora=sonda_con_permisos_ampliados)
    assert ok is False and "base:PERMITIDO" in motivo


def test_otra_cuenta_o_sin_configuracion_no_desbloquea(entorno):
    env, _ = entorno
    assert ai.puede_lanzar(dict(env, **{al.VARIABLE_CUENTA: "otra"}), verificar_ahora=lambda *a: {})[0] is False
    sin = {k: v for k, v in env.items() if k != al.VARIABLE_MODO}
    ok, motivo = ai.puede_lanzar(sin, verificar_ahora=lambda *a: {})
    assert ok is False and "NO_CONFIGURADO" in motivo


def test_resultado_manipulado_en_disco_no_desbloquea(entorno):
    env, res = entorno
    r = json.loads(res.read_text("utf-8"))
    r["A11"] = {"ok": True, "nota": "editado a mano"}
    res.write_text(json.dumps(r), "utf-8")
    ok, motivo = ai.puede_lanzar(env, verificar_ahora=lambda *a: {})
    assert ok is False and "FIRMA_NO_VALIDA" in motivo


def test_firmar_aislamiento_no_firma_un_resultado_que_falla(tmp_path):
    if sys.platform != "win32":
        pytest.skip("DPAPI")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import firmar_aislamiento as fa
    malo = tmp_path / "r.json"
    malo.write_text(json.dumps({"veredicto": "FALLA", "fallos": ["A1"]}), "utf-8")
    assert fa.main([str(malo), "--cuenta", "c", "--clave", str(tmp_path / "k"), "--salida", str(tmp_path / "s.json"),
                    "--firmante", "P", "--confirmo"]) == 1
    bueno = tmp_path / "b.json"
    bueno.write_text(json.dumps({"veredicto": ai.VEREDICTO_OK, "fallos": [], "A10": {"ok": 1}, "A11": {"ok": 1},
                                 "cuenta": "cauce_conector_t"}), "utf-8")
    assert fa.main([str(bueno), "--cuenta", "cauce_conector", "--clave", str(tmp_path / "k"), "--salida",
                    str(tmp_path / "s.json"), "--firmante", "Persona Ficticia", "--confirmo"]) == 0
    s = json.loads((tmp_path / "s.json").read_text("utf-8"))
    assert ai.comprobar_resultado(s, ai.leer_clave_firma(tmp_path / "k")) == []


@pytest.mark.parametrize("api,control,protegida", [
    ("HTTP_401", None, True), ("HTTP_403", None, True),
    ("ERROR_URLError", "HTTP_401", True),          # la cuenta no llega y Monitor sí: protegida (filtro WFP)
    ("ERROR_URLError", None, False),               # error sin control: no demuestra nada
    ("ERROR_URLError", "ERROR_URLError", False),   # Monitor tampoco llega: la API está caída, no demuestra nada
    ("HTTP_200", "HTTP_401", False), ("HTTP_404", None, False), ("HTTP_500", None, False), (None, None, False)])
def test_api_local_protegida_si_exige_sesion_o_es_inalcanzable(api, control, protegida):
    cfg = al.ConfigAislamiento("cauce_conector", Path("t"), red=[("1.1.1.1", 443)], api="http://127.0.0.1:1/api/x")
    salida = {"usuario": "cauce_conector", "privadas": [{"ref": "base", "resultado": "DENEGADO"}], "escritura": [],
              "trabajo": "PERMITIDO", "red": [{"ref": "r1", "resultado": "BLOQUEADO"}], "api": api}
    inf = al.evaluar_sonda(salida, cfg, [{"ref": "base"}], [{"ref": "r1", "control": "CONECTADO"}], control)
    assert (not any(f.startswith("api_local") for f in inf["fallos"])) is protegida


def test_la_sonda_recibe_systemroot_y_ningun_dato_del_perfil(entorno):
    """Hallado en la MSI: con un entorno vacío el Python de la sonda no arranca en Windows (SONDA_SIN_RESPUESTA)."""
    env, _ = entorno
    llamadas = []
    ai.puede_lanzar(dict(env, SYSTEMROOT=r"C:\Windows"), verificar_ahora=lambda *a: llamadas.append(a) or {})
    env_sonda = llamadas[0][3]
    assert env_sonda["SYSTEMROOT"] == r"C:\Windows" and env_sonda["PYTHONIOENCODING"] == "utf-8"
    assert env_sonda["USERPROFILE"] == env_sonda["HOME"]  # el perfil apunta a la carpeta de trabajo, no al de Monitor
