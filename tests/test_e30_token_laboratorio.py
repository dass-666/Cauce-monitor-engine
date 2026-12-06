"""E30 · T11: la credencial de LABORATORIO («token-prueba-portal-local») nunca sale hacia un destino que no sea este
equipo. Con un portal no local y sin token propio, se falla ANTES de hacer ninguna petición."""
from unittest import mock

import pytest

from monitoreo.captura import calendario, portal
from monitoreo.connectors.base import ConnectorError
from monitoreo.connectors.portal_dias import PortalDiasConnector
from monitoreo.connectors.portal_reservas import PortalReservasConnector

REMOTO = "https://portal.ejemplo.invalid"


def test_token_de_laboratorio_solo_hacia_este_equipo():
    for local in ("http://127.0.0.1:8200", "http://localhost:9370", "http://[::1]:8200"):
        assert portal.token_para(local) == portal.TOKEN_LOCAL
        assert portal.token_para(local, "propio") == "propio"
    with pytest.raises(portal.TokenNoPermitido):
        portal.token_para(REMOTO)
    with pytest.raises(portal.TokenNoPermitido):                 # ni aunque se configure a mano el de laboratorio
        portal.token_para(REMOTO, portal.TOKEN_LOCAL)
    assert portal.token_para(REMOTO, "token-propio-del-portal") == "token-propio-del-portal"
    with pytest.raises(portal.TokenNoPermitido):                 # «127.0.0.1.ejemplo» no es este equipo
        portal.token_para("http://127.0.0.1.ejemplo.invalid/")


def test_navegador_del_portal_falla_antes_de_elegir_conexion(monkeypatch):
    monkeypatch.setenv("MONITOREO_PORTAL_URL", REMOTO)
    monkeypatch.delenv("MONITOREO_PORTAL_TOKEN", raising=False)
    with mock.patch.object(portal, "NavegadorHTTP") as nav, mock.patch("monitoreo.conexiones.gestor") as gestor:
        with pytest.raises(portal.TokenNoPermitido):
            portal.navegador()
    nav.assert_not_called()
    gestor.assert_not_called()


def test_calendario_no_hace_la_peticion(monkeypatch):
    monkeypatch.setenv("MONITOREO_PORTAL_URL", REMOTO)
    monkeypatch.delenv("MONITOREO_PORTAL_TOKEN", raising=False)
    with mock.patch.object(calendario, "check_url"), mock.patch.object(calendario.httpx, "get") as get:
        with pytest.raises(calendario.CalendarioNoDisponible) as e:
            calendario.leer()
    get.assert_not_called()
    assert "no sale de este equipo" in str(e.value)


@pytest.mark.parametrize("clase", [PortalReservasConnector, PortalDiasConnector])
def test_conectores_no_envian_el_token_de_laboratorio_a_terceros(clase):
    with mock.patch("monitoreo.connectors.http_api.check_url"), \
            mock.patch(f"{clase.__module__}.check_url", create=True):
        c = clase({"url_base": REMOTO, "_allowed_hosts": ["portal.ejemplo.invalid"]})
    with mock.patch(f"{clase.__module__}.http_get", create=True) as get:
        with pytest.raises(ConnectorError) as e:
            if clase is PortalReservasConnector:
                c.fetch()
            else:
                c._token()
    get.assert_not_called()
    assert "no sale de este equipo" in str(e.value)


def test_con_token_propio_un_portal_no_local_si_lo_usa():
    with mock.patch("monitoreo.connectors.http_api.check_url"), mock.patch(
            "monitoreo.connectors.portal_reservas.check_url"):
        c = PortalReservasConnector({"url_base": REMOTO, "_token": "propio", "_allowed_hosts": ["portal.ejemplo.invalid"]})
    resp = mock.Mock(status_code=200)
    resp.json.return_value = {"horarios": []}
    with mock.patch("monitoreo.connectors.portal_reservas.http_get", return_value=resp) as get, \
            mock.patch("monitoreo.connectors.portal_reservas.raise_for_status"):
        c.fetch()
    assert get.call_args.args[2]["Authorization"] == "Bearer propio"
