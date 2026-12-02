"""E15 · Dominios registrados para observación y operación desde la interfaz (sin documentos dentro del programa)."""
from __future__ import annotations

import json

import pytest

from monitoreo.autorrelleno import puesto_seguro as ps
from monitoreo.planificador import fuentes_web as fw


@pytest.fixture
def env(tmp_path):
    f = tmp_path / "dominios_autorizados.json"
    f.write_text(json.dumps({"allowed_hosts": []}), "utf-8")
    copia = tmp_path / "allowed_hosts.json"
    envf = tmp_path / "env.json"
    envf.write_text(json.dumps({"CAUCE_ALLOWED_HOSTS_FILE": str(copia)}), "utf-8")
    return {ps.VARIABLE_PROXY_DOMINIOS: str(f), ps.VARIABLE_ENV: str(envf)}, copia


def test_e15_dominio_registrado_vale_para_proxy_forms_y_fuentes(env):
    e, copia = env
    with pytest.raises(ps.DominioInvalido):
        ps.autorizar_dominio(e, "127.0.0.1", "admin")                                 # solo nombres de dominio
    r = ps.autorizar_dominio(e, "https://citas.ejemplo.gob/turnos", "admin")         # se queda con el dominio
    assert r["dominio"] == "citas.ejemplo.gob" and ps.dominios(e) == ["citas.ejemplo.gob"]
    assert json.loads(copia.read_text("utf-8"))["allowed_hosts"] == ["citas.ejemplo.gob"]       # la copia de Forms
    assert fw.validar_url("https://citas.ejemplo.gob/turnos", None, produccion=False, env=e)["registrado"] is True
    with pytest.raises(fw.FuenteInvalida, match="no está registrado"):
        fw.validar_url("https://otro.ejemplo.gob/turnos", None, produccion=False, env=e)      # observar: registrado
    assert ps.retirar_dominio(e, "citas.ejemplo.gob") and ps.dominios(e) == []


def test_e15_analizar_pagina_publica_solo_si_el_sitio_admite_la_lectura(env, monkeypatch):
    e, _ = env
    monkeypatch.setattr(fw, "_robots_permite", lambda url, timeout_s=10.0: "/privado" not in url)
    a = fw.validar_url("https://publico.ejemplo.gob/turnos", None, produccion=False, env=e, solo_lectura=True)
    assert a == {"host": "publico.ejemplo.gob", "registrado": False, "solo_lectura": True}
    with pytest.raises(fw.FuenteInvalida, match="robots"):
        fw.validar_url("https://publico.ejemplo.gob/privado", None, produccion=False, env=e, solo_lectura=True)
    with pytest.raises(fw.FuenteInvalida, match="https"):
        fw.validar_url("http://publico.ejemplo.gob/turnos", None, produccion=False, env=e, solo_lectura=True)
