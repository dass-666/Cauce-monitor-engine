"""E21 · Monitor muestra los nodos remotos de Network Engine (solo lectura): qué nodo ejecuta cada consulta autorizada."""
from monitoreo.red_lectura import continuidad as rc
from monitoreo.red_lectura import emisor as em

ENV = {"MONITOREO_NETWORK_TOKEN_FILE": "x"}
VISTA = {"schema": "cauce.remote-nodes/1", "configured": True, "publisher": "activo", "stale": False, "age_s": 1.0,
         "nodes": [{"id": "casa2", "name": "Casa", "state": "online", "rtt_ms": 12.5,
                    "queries": {"active": False, "interval_s": 120, "paused_reason": "pausadas al iniciar el publicador (por defecto)",
                                "paused_by_restriction": False}, "targets": ["servicio-salud"]}],
         "history": [{"ts": 1.0, "node_id": "casa2", "node_name": "Casa", "target": "servicio-salud", "kind": "http_get",
                      "outcome": "ok", "http_status": 200, "total_ms": 1.2, "origin": "automatica"}],
         "events": [{"ts": 1.0, "node_id": "casa2", "kind": "desconexion", "text": "x"}]}


def _con(monkeypatch, cliente=None, sin_metodo=False, falla=None):
    class Lector:
        @staticmethod
        def from_token_file(ruta, port, timeout):
            if falla:
                raise falla
            return cliente

    class CC:
        CauceReadClient = type("R", (), {} if sin_metodo else {"from_token_file": Lector.from_token_file, "remote_nodes": None})

    if not sin_metodo:
        CC.CauceReadClient = Lector
        Lector.remote_nodes = True
    monkeypatch.setattr(em, "_importar", lambda env: CC)


class _Cli:
    def remote_nodes(self):
        return VISTA


def test_muestra_el_nodo_que_ejecuta_cada_consulta(monkeypatch):
    _con(monkeypatch, _Cli())
    v = rc.nodos(ENV)
    assert v["motor_responde"] is True
    assert v["history"][0]["node_name"] == "Casa" and v["history"][0]["origin"] == "automatica"
    assert v["nodes"][0]["queries"]["active"] is False                      # pausadas por defecto
    assert "desconexion" in [e["kind"] for e in v["events"]]


def test_sin_configurar_sin_metodo_o_con_fallo_no_se_da_por_bueno(monkeypatch):
    assert rc.nodos({}) == {"motor_responde": False, "motivo": "no_configurado"}
    _con(monkeypatch, sin_metodo=True)
    assert rc.nodos(ENV)["motivo"] == "network_engine_sin_nodos"
    _con(monkeypatch, falla=OSError("apagado"))
    assert rc.nodos(ENV) == {"motor_responde": False, "motivo": "OSError"}
