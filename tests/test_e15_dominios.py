"""E15 · Dominios externos expresamente autorizados desde la interfaz (puesto_seguro + fuentes web)."""
from __future__ import annotations

import json
from datetime import date, timedelta

import pytest

from monitoreo.autorrelleno import puesto_seguro as ps
from monitoreo.planificador import fuentes_web as fw

SHA = "a" * 64


@pytest.fixture
def env(tmp_path):
    f = tmp_path / "dominios_autorizados.json"
    f.write_text(json.dumps({"allowed_hosts": []}), "utf-8")
    copia = tmp_path / "allowed_hosts.json"
    envf = tmp_path / "env.json"
    envf.write_text(json.dumps({"CAUCE_ALLOWED_HOSTS_FILE": str(copia)}), "utf-8")
    return {ps.VARIABLE_PROXY_DOMINIOS: str(f), ps.VARIABLE_ENV: str(envf)}, copia


def test_e15_dominio_autorizado_con_documento_vale_para_proxy_forms_y_fuentes(env):
    e, copia = env
    hasta = (date.today() + timedelta(days=30)).isoformat()
    with pytest.raises(ps.DominioInvalido):
        ps.autorizar_dominio(e, "https://citas.ejemplo.gob/x", "OF-1", SHA, hasta, "admin")     # solo el dominio
    with pytest.raises(ps.DominioInvalido):
        ps.autorizar_dominio(e, "citas.ejemplo.gob", "OF-1", "corto", hasta, "admin")           # sin huella no entra
    with pytest.raises(ps.DominioInvalido):
        ps.autorizar_dominio(e, "citas.ejemplo.gob", "OF-1", SHA, "2020-01-01", "admin")        # vencida no entra
    ps.autorizar_dominio(e, "citas.ejemplo.gob", "OF-1", SHA, hasta, "admin")
    assert ps.dominios(e) == ["citas.ejemplo.gob"]
    assert json.loads(copia.read_text("utf-8"))["allowed_hosts"] == ["citas.ejemplo.gob"]       # la copia de Forms
    a = fw.validar_url("https://citas.ejemplo.gob/turnos", None, produccion=False, env=e)          # la autorización registrada
    assert a["ref"] == "OF-1" and a["host"] == "citas.ejemplo.gob"
    with pytest.raises(fw.FuenteInvalida):
        fw.validar_url("https://otro.ejemplo.gob/turnos", None, produccion=False, env=e)
    assert ps.retirar_dominio(e, "citas.ejemplo.gob") and ps.dominios(e) == []


def test_e15_dominio_vencido_deja_de_pasar(env):
    e, _ = env
    f = e[ps.VARIABLE_PROXY_DOMINIOS]
    json.dump({"allowed_hosts": ["viejo.ejemplo.gob", "sin-meta.ejemplo.gob"],
               "autorizaciones": {"viejo.ejemplo.gob": {"ref": "X", "documento_sha256": SHA, "vigente_hasta": "2020-01-01"}}},
              open(f, "w", encoding="utf-8"))
    assert ps.dominios(e) == ["sin-meta.ejemplo.gob"]                 # una lista antigua sin metadatos sigue igual
    with pytest.raises(fw.FuenteInvalida):
        fw.validar_url("https://viejo.ejemplo.gob/x", None, produccion=False, env=e)
