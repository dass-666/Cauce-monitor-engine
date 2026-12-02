"""E15 · Jornada: citas verificadas por consulta de solo lectura (Forms), distintas de un formulario recibido.
Forms FALSO local; datos ficticios."""
from __future__ import annotations

from .test_captura_dia import lab as _lab_dia  # noqa: F401
from .test_consentimiento_v22 import crear
from .test_e12_forms_puesto import _lab_c, forms, lab, portal  # noqa: F401  (fixtures)

VERIF = "verificado_por_consulta_lectura"


def _op(i, **mas):
    base = {"id": f"op_{i}", "estado": "confirmada", "folio": f"EA-{i}", "situacion": "cerrada", "motivo": VERIF,
            "origen": "http://127.0.0.1/index.php", "perfil": "citas_lab", "actualizada": f"2026-11-30T1{i}:00:00+00:00",
            "cita": {"servicio": "1", "fecha": "2026-12-01", "hora": "09:00", "zona": "Europe/Madrid"},
            "conciliacion": {"comprobado": ["identidad", "fecha"]}}
    return {**base, **mas}


def test_lista_solo_verificadas_locales_sin_datos_personales(lab, forms):  # noqa: F811
    forms.operaciones = [_op(1), _op(2, motivo="acuse_verificado"), _op(3, estado="incierta"),
                         _op(4, origen="https://externo.example/x"), _op(5, nombre="NO DEBE SALIR")]
    r = lab.c.get("/api/forms-puesto/citas-verificadas", headers=lab.h)
    assert r.status_code == 200, r.text
    assert [c["operacion"] for c in r.json()["citas"]] == ["op_5", "op_1"]
    assert r.json()["citas"][1]["cita"]["fecha"] == "2026-12-01" and "NO DEBE SALIR" not in r.text
    assert lab.c.get("/api/forms-puesto/citas-verificadas").status_code == 401


def test_la_cola_marca_la_cita_verificada_y_no_la_confunde_con_un_recibido(lab, forms):  # noqa: F811
    a, b = crear(lab), crear(lab)
    ra, rb = (lab.c.get(f"/api/expedientes/{x['id']}", headers=lab.h).json()["id_registro_previo"] for x in (a, b))
    forms.operaciones = [_op(1, referencia=ra), _op(2, referencia=rb, motivo="acuse_verificado", folio="LAB-2")]
    d = {x["id"]: x for x in lab.c.get(f"/api/forms-puesto/cola?ids={a['id']},{b['id']}", headers=lab.h).json()["expedientes"]}
    assert d[a["id"]]["veredicto"] == d[b["id"]]["veredicto"] == "RECIBIDO"      # ninguno se vuelve a preparar
    assert d[a["id"]]["operacion_verificada"] == "op_1" and not d[b["id"]]["operacion_verificada"]
    assert d[a["id"]]["preparable"] is False

def test_preparar_envia_la_referencia_aparte_si_el_perfil_no_la_escribe(lab, forms):  # noqa: F811
    forms.perfiles["sin_ref"] = dict(forms.perfiles["tramite_lab"], archivo="sin_ref",
                                     campos=[{"logico": "correo", "ruta": "correo"}])
    e = crear(lab)
    ref = lab.c.get(f"/api/expedientes/{e['id']}", headers=lab.h).json()["id_registro_previo"]
    assert lab.c.post(f"/api/expedientes/{e['id']}/forms-puesto/preparar", headers=lab.h, json={"perfil": "sin_ref"}).status_code == 200
    enviado = forms.recibido[-1]
    assert enviado["referencia"] == ref and "id_registro_previo" not in enviado["expediente"]