"""E16 · Disponibilidad APARENTE frente a COMPROBADA (página FICTICIA en 127.0.0.1, como TastyIgniter y Easy!Appointments):
- un día que el calendario muestra habilitado, sin lugares ni horas, es APARENTE: Monitor no lo cuenta ni genera avisos;
- con la API OFICIAL de solo lectura del sitio (declarada en el perfil y con credencial de lectura), las horas de cada día
  se comprueban por GET: con horas, DISPONIBLE; sin horas, AGOTADO; si la API falla, el día sigue aparente;
- la API se consulta solo con GET, al mismo sitio y con la credencial que guarda Monitor (nunca en el perfil)."""
from __future__ import annotations

import json
import threading
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from monitoreo.planificador import fuentes_web as fw
from monitoreo.planificador import observaciones as obs

from .test_observador_web import navegador

D = [(date.today() + timedelta(days=i)).isoformat() for i in (1, 2, 3)]


def _aria(iso: str) -> str:
    y, m, d = iso.split("-")
    mes = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
           "December"][int(m) - 1]
    return f"{mes} {int(d)}, {y}"


HTML = f"""<!doctype html><html><body><div id="cal">
  <span class="dia" aria-label="{_aria(D[0])}">1</span>
  <span class="dia" aria-label="{_aria(D[1])}">2</span>
  <span class="dia disabled" aria-label="{_aria(D[2])}">3</span>
</div></body></html>"""


class Sitio:
    def __init__(self):
        self.api: list[tuple[str, str | None]] = []
        self.horas = {D[0]: ["09:00", "09:30"], D[1]: []}
        yo = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _env(self, code, ctype, b):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):  # noqa: N802
                if self.path.startswith("/api/v1/availabilities"):
                    yo.api.append((self.command, self.headers.get("Authorization")))
                    if self.headers.get("Authorization") != "Bearer lectura-ok":
                        return self._env(401, "application/json", b"{}")
                    q = parse_qs(urlsplit(self.path).query)
                    assert q.get("serviceId") == ["1"]
                    return self._env(200, "application/json", json.dumps(yo.horas.get(q["date"][0], [])).encode())
                return self._env(200, "text/html; charset=utf-8", HTML.encode())

            def do_POST(self):  # noqa: N802
                yo.api.append(("POST", None))
                return self._env(405, "text/plain", b"no")
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def cerrar(self):
        self.srv.shutdown()
        self.srv.server_close()


PERFIL = {"zona": "#cal", "elemento": ".dia", "fecha": {"atributo": "aria-label", "formato": "TEXTO"},
          "estado": {"atributo": "class", "disponible": ["*"], "no_disponible": ["disabled"]}}
API = {"url": "/api/v1/availabilities", "parametro_fecha": "date", "parametros": {"serviceId": "1"}}


@pytest.fixture
def datos(tmp_path, monkeypatch):
    from monitoreo.config import settings
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    return tmp_path


@pytest.fixture
def sitio():
    s = Sitio()
    yield s
    s.cerrar()


def test_aparente_no_genera_eventos():
    assert "APARENTE" not in obs.ESTADOS_DIA            # Monitor ignora lo aparente (no cuenta ni a favor ni en contra)


def test_validacion_de_la_api():
    ok = fw.validar_perfil({**PERFIL, "disponibilidad_api": API}, "NOR-1")
    assert ok["disponibilidad_api"] == {**API, "horas": ""}
    for malo in ({**API, "url": "https://otro.example/api"}, {**API, "url": "/api?x=1"}, {**API, "metodo": "POST"},
                 {**API, "parametro_fecha": "1 mal"}):
        with pytest.raises(fw.FuenteInvalida):
            fw.validar_perfil({**PERFIL, "disponibilidad_api": malo}, "NOR-1")


def test_credencial_solo_en_monitor(datos):
    assert fw.entorno_api("cal", {**PERFIL, "disponibilidad_api": API}) == {}
    fw.guardar_credencial("cal", "lectura-ok")
    assert fw.entorno_api("cal", {**PERFIL, "disponibilidad_api": API}) == {"CAUCE_OBS_API_TOKEN": "lectura-ok"}
    assert fw.entorno_api("cal", PERFIL) == {}           # sin API declarada no se entrega
    assert "lectura-ok" not in json.dumps(fw.validar_perfil({**PERFIL, "disponibilidad_api": API}, "NOR-1"))


@navegador
def test_sin_api_lo_habilitado_es_aparente(sitio, datos):
    p = fw.probar({"nombre": "cal", "url": sitio.url, "tramite": "alta", "sucursal": "NOR-1", "perfil": PERFIL})
    dias = {d["fecha"]: d["estado"] for d in p["dias"]}
    assert dias == {D[0]: "APARENTE", D[1]: "APARENTE", D[2]: "AGOTADO"}, p
    assert p["disponibilidad"]["api"] == "no_declarada" and p["disponibilidad"]["aparentes"] == 2
    assert sitio.api == []


@navegador
def test_con_api_oficial_se_comprueba(sitio, datos):
    perfil = {**PERFIL, "disponibilidad_api": API}
    # declarada pero sin credencial: sigue aparente y no se consulta
    p = fw.probar({"nombre": "cal", "url": sitio.url, "tramite": "alta", "sucursal": "NOR-1", "perfil": perfil})
    assert p["disponibilidad"]["api"] == "sin_credencial" and sitio.api == []
    fw.guardar_credencial("cal", "lectura-ok")
    p = fw.probar({"nombre": "cal", "url": sitio.url, "tramite": "alta", "sucursal": "NOR-1", "perfil": perfil})
    dias = {d["fecha"]: d for d in p["dias"]}
    assert dias[D[0]]["estado"] == "DISPONIBLE" and dias[D[0]]["horas"] == ["09:00", "09:30"] and dias[D[0]]["origen"] == "api"
    assert dias[D[1]]["estado"] == "AGOTADO" and dias[D[1]]["origen"] == "api"
    assert dias[D[2]]["estado"] == "AGOTADO" and "origen" not in dias[D[2]]      # el calendario ya lo cerraba
    assert {m for m, _ in sitio.api} == {"GET"} and all(a == "Bearer lectura-ok" for _, a in sitio.api)
    # credencial equivocada: la API responde 401, nada se inventa (sigue aparente)
    fw.guardar_credencial("cal", "otra-credencial")
    p = fw.probar({"nombre": "cal", "url": sitio.url, "tramite": "alta", "sucursal": "NOR-1", "perfil": perfil})
    assert {d["fecha"]: d["estado"] for d in p["dias"]}[D[0]] == "APARENTE" and p["disponibilidad"]["errores"] >= 1
