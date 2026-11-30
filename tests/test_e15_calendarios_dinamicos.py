"""E15 · Calendarios de citas como los de Easy!Appointments, en general (página FICTICIA en 127.0.0.1):
fechas con el mes en letra (español e inglés), disponibilidad en las clases del día (un día visible no es un día
disponible), horas del día elegido en otra zona de la página (también «9:30 am») y zona horaria de la página distinta de
la de Monitor (una hora puede cambiar de día)."""
from __future__ import annotations

import pytest

from monitoreo.planificador import fuentes_web as fw

from .test_e15_fuentes_asistente import Pagina
from .test_observador_web import navegador

ZONAS = "".join(f'<option value="Europe/Z{i}">Z{i}</option>' for i in range(22))


def html(lengua: str = "es") -> str:
    f = (lambda d, m: f"{'lunes' if d == 30 else 'martes'}, {d} de {m} de 2026") if lengua == "es" else \
        (lambda d, m: f"{ {'noviembre': 'November', 'diciembre': 'December'}[m] } {d}, 2026")
    return f"""<!doctype html><html><body>
<select id="zona"><option value="Europe/Madrid" selected>Europe/Madrid</option>{ZONAS}</select>
<div id="cal">
  <span class="dia otro-mes" aria-label="{f(30, 'noviembre')}">30</span>
  <span class="dia" aria-label="{f(1, 'diciembre')}">1</span>
  <span class="dia selected" aria-label="{f(2, 'diciembre')}">2</span>
  <span class="dia disabled" aria-label="{f(3, 'diciembre')}">3</span>
  <span class="dia" aria-disabled="true" aria-label="{f(4, 'diciembre')}">4</span>
  <span class="dia" aria-label="{f(7, 'diciembre')}">7</span>
</div>
<div id="horas"><button>01:00</button><button>9:30 am</button><button disabled>10:00</button></div>
</body></html>"""


@pytest.fixture
def operacion_mx(monkeypatch):
    monkeypatch.setenv("MONITOREO_ZONA_HORARIA", "America/Mexico_City")


@navegador
@pytest.mark.parametrize("lengua", ["es", "en"])
def test_calendario_con_mes_en_letra_dias_horas_y_zona(lengua, operacion_mx):
    pag = Pagina(html(lengua))
    try:
        r = fw.analizar(pag.url)
        assert r["estado"] == "PROPUESTA", r
        c = r["candidatos"][0]
        assert (c["zona"], c["elemento"], c["elementos"]) == ("#cal", ".dia", 6)
        assert c["perfil"]["fecha"] == {"atributo": "aria-label", "formato": "TEXTO"}
        prop = {v["texto"]: v["propuesta"] for v in c["estado"]["valores"]}
        assert prop["disabled"] == "no_disponible" and prop["otro-mes"] == "no_disponible" and prop["*"] == "disponible"
        assert any(x.get("atributo") == "class" for x in c["campos"])      # la pantalla puede elegirla
        assert c["horario"]["zona"] == "#horas" and c["horario"]["seleccionado"] == ".selected"
        assert c["zona_horaria"] == "@#zona"
        perfil = {**c["perfil"], "estado": {"atributo": "class", "disponible": ["*"], "no_disponible": ["disabled", "otro-mes"]},
                  "horario": {"zona": "#horas", "elemento": "button", "seleccionado": ".selected", "recorrer": 0},
                  "zona_horaria": "@#zona"}
        p = fw.probar({"nombre": "cal", "url": pag.url, "tramite": "alta", "sucursal": "NOR-1", "perfil": perfil})
        assert (p["vista"] or {}).get("estado") == "ACTIVA" and p["no_reconocidos"] == [], p
        dias = {d["fecha"]: d for d in p["dias"]}
        # un día visible NO es un día disponible
        assert dias["2026-11-30"]["estado"] == "AGOTADO"          # de otro mes
        assert dias["2026-12-03"]["estado"] == "AGOTADO"          # deshabilitado por clase
        assert dias["2026-12-04"]["estado"] == "AGOTADO"          # aria-disabled
        assert dias["2026-12-01"]["estado"] == dias["2026-12-02"]["estado"] == "DISPONIBLE"   # con horas leídas
        # parece disponible en el calendario, pero nadie leyó sus horas: no se presupone
        assert dias["2026-12-07"]["estado"] == "SIN_CONSULTAR"
        # horas del día elegido (2-dic en Madrid) llevadas a Ciudad de México: 01:00 Madrid = 18:00 del 1-dic
        assert p["horas_del_dia"] == {"fecha": "2026-12-02", "horas": ["01:00", "09:30"]}
        assert dias["2026-12-02"]["horas"] == ["02:30"] and dias["2026-12-01"]["horas"] == ["18:00"]
        assert p["zona_horaria"] == {"pagina": "Europe/Madrid", "operacion": "America/Mexico_City", "aviso": None}
    finally:
        pag.cerrar()


def test_validacion_de_horario_y_zona():
    base = {"zona": "#cal", "elemento": ".dia", "fecha": {"atributo": "aria-label", "formato": "TEXTO"}}
    ok = fw.validar_perfil({**base, "horario": {"zona": "#horas", "elemento": "button", "seleccionado": ".selected",
                                                "recorrer": 3}, "zona_horaria": "Europe/Madrid"}, "NOR-1")
    assert ok["horario"]["recorrer"] == 3 and ok["zona_horaria"] == "Europe/Madrid"
    for malo, campo in (({"horario": {"zona": "#h", "elemento": "b", "seleccionado": ".s", "recorrer": 11}}, "recorrer"),
                        ({"horario": {"zona": "#h", "elemento": "b"}}, "seleccionado"),
                        ({"zona_horaria": "Marte/Olympus"}, "zona_horaria")):
        with pytest.raises(fw.FuenteInvalida, match=campo):
            fw.validar_perfil({**base, **malo}, "NOR-1")
