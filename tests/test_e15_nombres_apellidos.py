"""E15 · Nombre(s) y apellido(s) por separado en el expediente de Monitor, compatibles con los expedientes existentes:
«nombre» sigue siendo el nombre completo (y la huella de duplicado no cambia); las partes son opcionales, se validan, se
enmascaran y se anonimizan como el nombre; nunca se dividen solas."""
from __future__ import annotations

from datetime import datetime

from monitoreo.captura import validacion as val
from monitoreo.captura.retencion import _anonimizar
from monitoreo.models import Expediente

from .test_captura_datos import BASE, REG, api  # noqa: F401  (fixture)


def test_validacion_de_partes():
    sin_nombre = {k: v for k, v in BASE.items() if k != "nombre"}
    r = val.validar({**sin_nombre, "nombres": " Laura ", "apellidos": "Ficticia  Pérez"}, REG)
    assert r.ok and r.datos["nombres"] == "Laura" and r.datos["apellidos"] == "Ficticia Pérez"
    assert r.datos["nombre"] == "Laura Ficticia Pérez"
    # el nombre completo, si llega, tiene que coincidir con las partes
    assert "nombre" in val.validar({**BASE, "nombres": "Ana", "apellidos": "García"}, REG).errores
    # una sola parte no basta
    assert "apellidos" in val.validar({**sin_nombre, "nombres": "Laura"}, REG).errores
    # compatibilidad: solo «nombre», como hasta ahora, sin partes
    r = val.validar(BASE, REG)
    assert r.ok and "nombres" not in r.datos and "apellidos" not in r.datos
    # la huella de duplicado es la misma con o sin partes
    assert val.huella_duplicado("Laura Ficticia Pérez", "1990-05-04", "alta") == \
        val.huella_duplicado(r.datos["nombre"], "1990-05-04", "alta")


def test_api_alta_vista_modificacion_y_duplicado(api):  # noqa: F811
    c, h = api
    sin_nombre = {k: v for k, v in BASE.items() if k != "nombre"}
    r = c.post("/api/expedientes", headers=h, json={**sin_nombre, "nombres": "Laura", "apellidos": "Ficticia Pérez"})
    assert r.status_code == 201, r.text
    eid = r.json()["id"]
    assert "Laura" not in r.json()["nombres"] and "Ficticia" not in r.json()["apellidos"]   # enmascarados
    f = c.get(f"/api/expedientes/{eid}", headers=h).json()
    assert (f["nombre"], f["nombres"], f["apellidos"]) == ("Laura Ficticia Pérez", "Laura", "Ficticia Pérez")
    # el mismo titular con solo el nombre completo: es el mismo (duplicado)
    assert c.post("/api/expedientes", headers=h, json=BASE).status_code == 409
    # cambiar SOLO el nombre completo deja las partes vacías (no se dividen solas)
    r = c.patch(f"/api/expedientes/{eid}", headers=h, json={"version": f["version"], "nombre": "Laura María Ficticia Pérez"})
    assert r.status_code == 200, r.text
    assert (r.json()["nombre"], r.json()["nombres"], r.json()["apellidos"]) == ("Laura María Ficticia Pérez", None, None)


def test_expediente_existente_sin_partes_y_anonimizado():
    e = Expediente(nombre="Laura Ficticia Pérez", nombres="Laura", apellidos="Ficticia Pérez", version=1)
    _anonimizar(e, datetime(2026, 11, 30))
    assert e.nombres is None and e.apellidos is None and e.nombre == "(anonimizado)"
