"""E15 · Asistente de páginas observadas: análisis de estructura en SOLO LECTURA sobre sitios PROPIOS de laboratorio.

Propone zona, elemento, fecha, disponibilidad, lugares, hora y ubicación; se detiene ante un control de acceso, ante una
página sin estructura reconocible y avisa si hay dos estructuras igual de plausibles. Lo propuesto, tal cual, se puede
probar (vista previa) con el observador de siempre y reconoce los días."""
from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from laboratorio_web.servidor import SitioTurnos
from monitoreo.planificador import fuentes_web as fw

from .test_observador_web import navegador

TURNOS = [{"lugar": "Oficina Norte Centro", "fecha": "02/12/2026", "hora": "09:00", "estado": "Disponible", "cupo": 3},
          {"lugar": "Oficina Norte Poniente", "fecha": "03/12/2026", "hora": "10:30", "estado": "Sin lugares", "cupo": 0},
          {"lugar": "Oficina Norte Centro", "fecha": "04/12/2026", "hora": "11:00", "estado": "Disponible", "cupo": 1}]


class Pagina:
    def __init__(self, html: str):
        cuerpo = html.encode()

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}/"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def cerrar(self):
        self.srv.shutdown()
        self.srv.server_close()


@pytest.fixture
def sitio():
    s = SitioTurnos().iniciar()
    s.poner(turnos=TURNOS)
    yield s
    s.detener()


@navegador
def test_propone_el_perfil_y_lo_propuesto_reconoce_los_dias(sitio):
    r = fw.analizar(sitio.url)
    assert r["estado"] == "PROPUESTA", r
    c = r["candidatos"][0]
    assert (c["zona"], c["elemento"], c["elementos"]) == ("#turnos", ".turno", 3)
    assert c["fecha"]["formato"] == "DD/MM/AAAA" and c["fecha"]["selector"] == ".dia"
    assert {v["texto"]: v["propuesta"] for v in c["estado"]["valores"]} == {"Disponible": "disponible", "Sin lugares": "no_disponible"}
    assert c["libres"]["selector"] == ".cupo" and c["hora"]["selector"] == ".hora" and c["ubicacion"]["selector"] == ".lugar"
    assert set(c["ubicacion"]["valores"]) == {"Oficina Norte Centro", "Oficina Norte Poniente"}
    assert {x.get("selector") for x in c["campos"]} >= {".lugar", ".hora", ".estado", ".cupo"}
    # lo que arma la pantalla con esa propuesta (sin escribir selectores) y la vista previa de siempre
    perfil = {**c["perfil"], "estado": {"selector": ".estado", "disponible": ["Disponible"], "no_disponible": ["Sin lugares"]},
              "libres": {"selector": ".cupo", "patron": r"(\d+)"}, "hora": {"selector": ".hora", "patron": r"(\d{1,2}:\d{2})"},
              "ubicacion": {"selector": ".lugar"}, "ubicaciones": {"Oficina Norte Centro": "NOR-1", "Oficina Norte Poniente": "NOR-2"}}
    p = fw.probar({"nombre": "asistente", "url": sitio.url, "tramite": "alta", "perfil": perfil})
    assert (p["vista"] or {}).get("estado") == "ACTIVA" and p["no_reconocidos"] == [], p
    assert {(d["sucursal"], d["fecha"], d["estado"]) for d in p["dias"]} == {
        ("NOR-1", "2026-12-02", "DISPONIBLE"), ("NOR-2", "2026-12-03", "AGOTADO"), ("NOR-1", "2026-12-04", "DISPONIBLE")}
    assert sitio.envios == 0                                                  # solo lectura: nada enviado


@navegador
def test_se_detiene_ante_un_control_de_acceso(sitio):
    sitio.poner(captcha=True)
    r = fw.analizar(sitio.url)
    assert r["estado"] == "BLOQUEADO" and r["candidatos"] == [] and "recaptcha" in r["motivo"]


@navegador
def test_dos_estructuras_igual_de_plausibles_son_ambiguas_y_sin_fechas_no_hay_estructura():
    lista = lambda i, n: "".join(f'<li class="c{i}"><span class="f">0{d}/12/2026</span> <b>Disponible</b></li>' for d in range(1, n + 1))
    p = Pagina(f'<html><body><ul id="a">{lista(1, 3)}</ul><ul id="b">{lista(2, 3)}</ul></body></html>')
    try:
        r = fw.analizar(p.url)
        assert r["estado"] == "AMBIGUO" and len(r["candidatos"]) == 2 and r["motivo"], r
    finally:
        p.cerrar()
    p = Pagina("<html><body><p>Sin turnos publicados</p></body></html>")
    try:
        assert fw.analizar(p.url)["estado"] == "SIN_ESTRUCTURA"
    finally:
        p.cerrar()


def test_las_reglas_de_acceso_se_aplican_antes_de_abrir_nada(monkeypatch):
    with pytest.raises(fw.FuenteInvalida):
        fw.analizar("http://ejemplo.test/turnos")                            # externo sin https
    with pytest.raises(fw.FuenteInvalida):
        fw.analizar("https://ejemplo.test/turnos")                           # host no permitido, sin autorización
    monkeypatch.setenv("MONITOREO_ENTORNO", "produccion")
    with pytest.raises(fw.FuenteInvalida):
        fw.analizar("http://127.0.0.1:9/turnos.html")                        # local: solo en laboratorio
