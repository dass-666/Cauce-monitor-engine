"""E27 · «Jornada» muestra el domicilio de cada nodo, sus conexiones físicas (sin IP), la pausa general, los servicios
restringidos y las consultas inciertas; con un Network Engine anterior (sin esos campos) sigue funcionando.

Mismo método que test_e22_jornada_disponibilidad: pinta ``jornadaNodos`` en un Chromium sin red. Datos ficticios.
Con E27_CAPTURAS=<carpeta> guarda además una captura de la tabla (para el informe; no cambia el resultado).
"""
from __future__ import annotations

import json
import os
import subprocess

from .test_e22_jornada_disponibilidad import WEB, _funcion, _nodo, navegador


def _enl(i, nombre, rol, prov, estado, activo=False, ms=None):
    return {"id": i, "name": nombre, "role": rol, "provider": prov, "kind": i, "state": estado, "age_s": 4,
            "latency_ms": ms, "loss_pct": 0, "availability_pct": 100, "active": activo}


def _vista(e27=True):
    a, b, c = _nodo("msi-central", "disponible", "fresh"), _nodo("ronaldo-pc", "disponible", "fresh"), _nodo("viejo", "desconocido")
    if e27:
        a.update(location_id="oficina", status="activo", links={"reported": True, "continuity": {"enabled": True}, "links": [
            _enl("ethernet", "Cable", "principal", "ISP A", "sin_internet"), _enl("telefono", "Teléfono", "respaldo", "ISP B", "disponible", True, 48)]})
        b.update(location_id="casa-ronaldo", status="pausado", links={"reported": True, "continuity": {"enabled": False}, "links": [
            _enl("ethernet", "Cable", "principal", "ISP R", "disponible", True, 20)]})
    v = {"motor_responde": True, "configured": True, "publisher": "activo", "stale": False, "history": [], "events": [],
         "nodes": [a, b, c]}
    if e27:
        v["locations"] = [{"id": "oficina", "name": "Oficina central", "nodes": ["msi-central"]},
                          {"id": "casa-ronaldo", "name": "Casa de Ronaldo (simulada)", "nodes": ["ronaldo-pc"]}]
        v["fleet"] = {"paused_all": True, "blocked_services": ["servicio-propio.example"], "uncertain_operations": 1}
    return v


def _pinta(tmp_path, vista, captura=None):
    app = (WEB / "app.js").read_text(encoding="utf-8")
    jornada = (WEB / "jornada.js").read_text(encoding="utf-8")
    ini, fin = jornada.index("// E21 · nodos remotos"), jornada.index("\nasync function", jornada.index("function jornadaNodos("))
    codigo = "\n".join([_funcion(app, "h"), _funcion(app, "table"), "const fmtTime = (x) => x;", jornada[ini:fin],
                        f"document.body.append(jornadaNodos({json.dumps(vista)}));"])
    css = (WEB / "app.css").read_text(encoding="utf-8") if (WEB / "app.css").exists() else ""
    script = tmp_path / "pinta.js"
    script.write_text("""
const { chromium } = require('playwright');
(async () => {
  const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 1300, height: 600 }, deviceScaleFactor: 2 });
  const errores = []; p.on('pageerror', e => errores.push(String(e)));
  await p.setContent('<html><head><style>' + %s + '</style></head><body style="padding:16px"></body></html>');
  await p.addScriptTag({ content: %s });
  const dom = await p.$$eval('[data-domicilio]', els => els.map(e => e.textContent));
  const enl = await p.$$eval('[data-enlace]', els => els.map(e => [e.dataset.enlace, e.textContent]));
  const sin = await p.$$eval('[data-conexiones="no_informado"]', els => els.length);
  const flota = { pausa: await p.$$eval('[data-pausa-general]', e => e.length), restr: await p.$$eval('[data-servicio-restringido]', e => e.map(x => x.dataset.servicioRestringido)),
                  inciertas: await p.$$eval('[data-inciertas]', e => e.map(x => x.dataset.inciertas)) };
  const texto = await p.evaluate(() => document.body.innerText);
  if (%s) await p.screenshot({ path: %s, fullPage: true });
  console.log(JSON.stringify({ errores, dom, enl, sin, flota, texto })); await b.close();
})();
""" % (json.dumps(css), json.dumps(codigo), json.dumps(bool(captura)), json.dumps(str(captura or ""))), encoding="utf-8")
    out = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


@navegador
def test_jornada_muestra_domicilios_conexiones_y_flota_sin_ip(tmp_path):
    cap = os.environ.get("E27_CAPTURAS")
    r = _pinta(tmp_path, _vista(), os.path.join(cap, "e27_jornada_domicilios_conexiones.png") if cap else None)
    assert r["errores"] == []
    assert r["dom"] == ["Oficina central", "Casa de Ronaldo (simulada)"]
    assert ["telefono", "Teléfono (en uso): ok · 48 ms"] in r["enl"]
    assert ["ethernet", "Cable: sin internet"] in r["enl"]
    assert r["flota"] == {"pausa": 1, "restr": ["servicio-propio.example"], "inciertas": ["1"]}
    assert "Pausado por el operador" in r["texto"]
    assert "192.168." not in r["texto"] and "100." not in r["texto"]


@navegador
def test_jornada_con_network_engine_anterior(tmp_path):
    r = _pinta(tmp_path, _vista(e27=False))
    assert r["errores"] == []
    assert r["sin"] == 3 and r["enl"] == [] and r["flota"] == {"pausa": 0, "restr": [], "inciertas": []}
