"""E30 · T13 (decisión D-1): en producción Monitor NO elige interfaz ni fija la IP de origen hacia el portal; el tráfico
sigue la ruta del sistema y no cambia de conexión a mitad de una operación. En laboratorio sigue el gestor de siempre
(E14 no cambia), salvo MONITOREO_RUTA_SISTEMA=1."""
from unittest import mock

from monitoreo.captura import portal

REMOTO = "https://portal.ejemplo.invalid"


class GestorQueNoDebeUsarse:
    def __getattr__(self, nombre):
        raise AssertionError(f"en ruta del sistema no se consulta el gestor de conexiones ({nombre})")


def _navegador(monkeypatch, entorno, ruta=None):
    monkeypatch.setenv("MONITOREO_ENTORNO", entorno)
    monkeypatch.setenv("MONITOREO_PORTAL_URL", REMOTO)
    monkeypatch.setenv("MONITOREO_PORTAL_TOKEN", "token-propio-del-portal")
    if ruta is None:
        monkeypatch.delenv("MONITOREO_RUTA_SISTEMA", raising=False)
    else:
        monkeypatch.setenv("MONITOREO_RUTA_SISTEMA", ruta)
    with mock.patch.object(portal, "NavegadorHTTP") as nav, \
            mock.patch("monitoreo.conexiones.gestor", return_value=GestorQueNoDebeUsarse()):
        n = portal.navegador(operacion="nueva_sesion")
    return n, nav.call_args.kwargs


def test_produccion_usa_la_ruta_del_sistema_sin_ip_de_origen_ni_cambio_de_conexion(monkeypatch):
    n, kw = _navegador(monkeypatch, "produccion")
    assert kw["local_address"] is None
    assert n.conexion == portal.SISTEMA
    assert kw["cambiar_conexion"]("timeout") is None              # nunca se reengancha por otra interfaz
    kw["informar"]("RED", 12.0, "corte")                           # no consulta ni marca nada en el gestor


def test_produccion_no_admite_volver_al_gestor(monkeypatch):
    n, kw = _navegador(monkeypatch, "produccion", ruta="0")
    assert kw["local_address"] is None and n.conexion == portal.SISTEMA


def test_laboratorio_sigue_con_el_gestor_salvo_que_se_pida(monkeypatch):
    monkeypatch.setenv("MONITOREO_ENTORNO", "desarrollo")
    monkeypatch.delenv("MONITOREO_RUTA_SISTEMA", raising=False)
    assert portal.ruta_del_sistema() is False
    n, kw = _navegador(monkeypatch, "desarrollo", ruta="1")
    assert kw["local_address"] is None and n.conexion == portal.SISTEMA
