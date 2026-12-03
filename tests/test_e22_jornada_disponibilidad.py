"""E22 · «Jornada» distingue disponible, degradado, desconectado, recuperado, desconocido y la antigüedad de la medición de
adaptadores del nodo remoto; con un Network Engine anterior (sin los campos nuevos) sigue mostrando el estado bruto.

Pinta ``jornadaNodos`` (monitoreo/web/jornada.js) en un Chromium sin red, con las funciones h/table de app.js copiadas
tal cual. Datos ficticios; no hay nodos ni Network Engine reales.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from monitoreo.red_lectura import continuidad as rc
from monitoreo.red_lectura import emisor as em

WEB = Path(__file__).resolve().parents[1] / "monitoreo" / "web"


def _playwright() -> bool:
    if not shutil.which("node"):
        return False
    return subprocess.run(["node", "-e", "require('playwright')"], capture_output=True).returncode == 0


navegador = pytest.mark.skipif(not _playwright(), reason="sin Node.js + Playwright")


def _nodo(nid, disp=None, adapt=None, state="online", fallos=0):
    n = {"id": nid, "name": nid, "state": state, "rtt_ms": 12.0, "targets": ["servicio-salud"],
         "queries": {"active": False, "interval_s": 120, "paused_reason": None, "paused_by_restriction": False}}
    if disp:
        n["availability"] = {"display": disp, "state": disp, "classified": True, "consecutive_failures": fallos}
    if adapt:
        n["adapters"] = {"state": adapt, "age_s": 33.0}
    return n


VISTA = {"motor_responde": True, "configured": True, "publisher": "activo", "stale": False, "history": [],
         "nodes": [_nodo("disp", "disponible", "fresh"), _nodo("degr", "degradado", "fresh", fallos=1),
                   _nodo("caido", "desconectado", "no_informado", "offline", fallos=4), _nodo("recu", "recuperado", "stale"),
                   _nodo("desc", "desconocido", "expired"), _nodo("viejo", state="offline")],
         "events": [{"ts": 1.0, "node_id": "degr", "kind": "fallo_puntual", "text": "x"},
                    {"ts": 2.0, "node_id": "caido", "kind": "desconexion", "text": "y"}]}


def _funcion(src: str, nombre: str) -> str:
    i = src.index(f"function {nombre}(")
    j = src.index("\n}\n", i)
    return src[i:j + 3]


@navegador
def test_jornada_pinta_cada_estado_y_es_compatible_con_network_engine_anterior(tmp_path):
    app = (WEB / "app.js").read_text(encoding="utf-8")
    jornada = (WEB / "jornada.js").read_text(encoding="utf-8")
    ini, fin = jornada.index("// E21 · nodos remotos"), jornada.index("\nasync function", jornada.index("function jornadaNodos("))
    codigo = "\n".join([_funcion(app, "h"), _funcion(app, "table"), "const fmtTime = (x) => x;", jornada[ini:fin],
                        f"document.body.append(jornadaNodos({json.dumps(VISTA)}));"])
    script = tmp_path / "pinta.js"
    script.write_text("""
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage(); const errores = [];
  p.on('pageerror', e => errores.push(String(e)));
  await p.setContent('<html><body></body></html>');
  await p.addScriptTag({ content: %s });
  const filas = await p.$$eval('[data-disponibilidad]', els => els.map(e => [e.dataset.disponibilidad, e.textContent,
    (e.closest('tr').querySelector('[data-adaptadores]') || {}).dataset?.adaptadores || null]));
  const eventos = await p.$$eval('[data-evento]', els => els.map(e => [e.dataset.evento, e.textContent]));
  console.log(JSON.stringify({ errores, filas, eventos })); await b.close();
})();
""" % json.dumps(codigo), encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    r = json.loads(out.stdout.strip().splitlines()[-1])
    assert r["errores"] == []
    filas = {f[0] + "|" + str(f[2]): f[1] for f in r["filas"]}
    assert filas == {"disponible|fresh": "Disponible", "degradado|fresh": "Conectividad degradada · 1 fallo(s) seguido(s)",
                     "desconectado|no_informado": "Desconectado · 4 fallo(s) seguido(s)", "recuperado|stale": "Recuperado",
                     "desconocido|expired": "Desconocido",
                     "offline|no_informado": "Sin respuesta"}           # NE anterior: estado bruto, como antes
    assert dict(r["eventos"]) == {"fallo_puntual": "Fallo puntual", "desconexion": "Desconexión"}


def test_monitor_pasa_los_campos_nuevos_sin_tocarlos(monkeypatch):
    class Cli:
        def remote_nodes(self):
            return {k: v for k, v in VISTA.items() if k != "motor_responde"}

    class Lector:
        remote_nodes = True

        @staticmethod
        def from_token_file(ruta, port, timeout):
            return Cli()

    monkeypatch.setattr(em, "_importar", lambda env: type("CC", (), {"CauceReadClient": Lector}))
    v = rc.nodos({"MONITOREO_NETWORK_TOKEN_FILE": "x"})
    assert v["nodes"][1]["availability"]["display"] == "degradado"
    assert v["nodes"][3]["adapters"] == {"state": "stale", "age_s": 33.0}
    assert "availability" not in v["nodes"][5]                       # agente/NE anterior: no se inventa nada
    assert not re.search(r"\d+\.\d+\.\d+\.\d+", json.dumps(v))        # sin direcciones IP
