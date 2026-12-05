"""Folio DECLARADO: atomicidad, concurrencia, coherencia tras verificar y caminos que no deben confirmarlo ni duplicarlo.

Condiciones de Diego (04-12) para fusionar el PR #26:
1-2. Dos declaraciones simultáneas con folios distintos no registran dos constancias; si la reservación cambió entre
     la lectura y la escritura (rowcount != 1) se revierte la transacción completa.
4.   Constancia, reservación e historial coherentes tras una verificación con éxito, fallida o interrumpida.
5.   Concurrencia determinista en SQLite y PostgreSQL (el fixture `lab` corre en ambos si MONITOREO_TEST_PG existe).
6.   Una operación pendiente no se confirma ni se duplica por otros caminos existentes.
"""
from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

from monitoreo.autorrelleno import coincidencia as cz
from monitoreo.autorrelleno import folio_declarado as fd
from monitoreo.captura import expedientes as ex_mod
from monitoreo.captura import seguimiento
from monitoreo.captura import ventanilla as vt
from monitoreo.db import utcnow
from monitoreo.api.deps import CurrentUser
from monitoreo.models import (Atencion, AuditLog, CapturaManual, Expediente, ExpedienteEvento, PlanElemento,
                              Operator, Reservacion, User)

from .test_autorrelleno_coincidencia import (esperar, folio, lab, persona_confirma_en_portal, portal,  # noqa: F401
                                             preparar_coincidencia, pulsar)
from .test_folio_declarado import declarar, lista_sin_via, nada_confirmado


def usuario(lab, nombre="op1"):
    with lab.db.session() as s:
        u = s.scalar(select(User).where(User.username == nombre))
        op = s.scalar(select(Operator.id).where(Operator.user_id == u.id))
        return CurrentUser(u.id, u.username, u.role, op, "")


def constancias(lab):
    with lab.db.session() as s:
        return [(c.folio, c.estado) for c in s.scalars(select(CapturaManual).order_by(CapturaManual.id))]


def tipos(lab, exp_id):
    with lab.db.session() as s:
        return [e.tipo for e in s.scalars(select(ExpedienteEvento).where(ExpedienteEvento.expediente_id == exp_id)
                                          .order_by(ExpedienteEvento.id))]


def marca(lab, rid):
    with lab.db.session() as s:
        r = s.get(Reservacion, rid)
        return r.estado, (r.evidencia or {}).get("folio_declarado"), r.updated_at


def a_la_vez(lab, rid, folios):
    """Dos declaraciones simultáneas. La primera se detiene DENTRO de su transacción (constancia insertada, reservación
    sin marcar) hasta que la segunda ya está en marcha; así se solapan siempre, en cualquier orden de llegada."""
    u = usuario(lab)
    segunda_en_marcha = threading.Event()
    primera_dentro = threading.Event()
    original = fd._antes_de_marcar

    def pausa(s, res_id):
        if threading.current_thread().name == "A":
            primera_dentro.set()
            segunda_en_marcha.wait(10)
            time.sleep(0.4)          # la segunda ya está esperando el candado (o el BEGIN IMMEDIATE de SQLite)
        original(s, res_id)

    out = {}

    def correr(nombre, f):
        if nombre == "B":
            primera_dentro.wait(10)
            segunda_en_marcha.set()
        try:
            out[nombre] = ("OK", fd.declarar(lab.db, u, rid, f, f, True, utcnow()))
        except cz.ErrorFolio as e:
            out[nombre] = (e.codigo, None)

    fd._antes_de_marcar = pausa
    try:
        hs = [threading.Thread(target=correr, args=(n, f), name=n) for n, f in zip("AB", folios)]
        for h in hs:
            h.start()
        for h in hs:
            h.join(30)
    finally:
        fd._antes_de_marcar = original
    return out


# ---------------------------------------------------------------- 1-2. atomicidad, idempotencia y rowcount
def test_dos_declaraciones_simultaneas_con_folios_distintos_registran_solo_una(lab):
    k = lista_sin_via(lab, lab.ops["op1"])
    out = a_la_vez(lab, k["rid"], ["ABC-1111", "XYZ-2222"])
    assert out["A"][0] == "OK", out
    assert out["B"][0] == "YA_DECLARADO", out
    assert constancias(lab) == [("ABC-1111", "DECLARADA")]
    estado, dec, _ = marca(lab, k["rid"])
    assert estado == "PREPARADA" and dec["folio"] == "ABC-1111" and dec["estado"] == fd.PENDIENTE
    assert tipos(lab, k["exp_id"]).count("FOLIO_DECLARADO") == 1
    nada_confirmado(lab, k)


def test_dos_declaraciones_simultaneas_del_mismo_folio_son_idempotentes(lab):
    k = lista_sin_via(lab, lab.ops["op1"])
    out = a_la_vez(lab, k["rid"], ["ABC-1111", "ABC-1111"])
    assert out["A"][0] == "OK" and out["A"][1]["repetido"] is False, out
    assert out["B"][0] == "OK" and out["B"][1]["repetido"] is True, out
    assert out["A"][1]["declarado"]["captura_id"] == out["B"][1]["declarado"]["captura_id"]
    assert constancias(lab) == [("ABC-1111", "DECLARADA")]
    assert tipos(lab, k["exp_id"]).count("FOLIO_DECLARADO") == 1


def test_si_la_reservacion_cambio_entre_lectura_y_escritura_se_revierte_todo(lab):
    """rowcount != 1 en la marca de la reservación: no queda constancia, ni marca, ni evento, ni auditoría."""
    k = lista_sin_via(lab, lab.ops["op1"])
    antes = marca(lab, k["rid"])
    original = fd._antes_de_marcar

    def otro_cambio(s, res_id):           # otro proceso tocó la reservación (otra versión) dentro de la ventana
        t = Reservacion.__table__
        s.execute(update(t).where(t.c.id == res_id).values(updated_at=antes[2].replace(year=2000)))

    fd._antes_de_marcar = otro_cambio
    try:
        with pytest.raises(cz.ErrorFolio) as e:
            fd.declarar(lab.db, usuario(lab), k["rid"], "ABC-1111", "ABC-1111", True, utcnow())
    finally:
        fd._antes_de_marcar = original
    assert e.value.codigo == "CAMBIO_CONCURRENTE"
    assert constancias(lab) == []
    assert marca(lab, k["rid"]) == antes                  # ni la marca ni el cambio de la ventana sobreviven
    assert "FOLIO_DECLARADO" not in tipos(lab, k["exp_id"])
    with lab.db.session() as s:
        assert s.scalar(select(AuditLog).where(AuditLog.action == "folio_declarado")) is None
    # y después se puede declarar con normalidad
    assert declarar(lab, lab.ops["op1"], k["rid"], "ABC-1111").status_code == 200
    assert constancias(lab) == [("ABC-1111", "DECLARADA")]


# ---------------------------------------------------------------- 4. coherencia tras la verificación posterior
def _con_via(lab, rid):
    with lab.db.session() as s:
        s.get(Reservacion, rid).contrato = next(iter(cz.ADAPTADOR_POR_CONTRATO))


def test_verificacion_con_exito_deja_constancia_reservacion_e_historial_coherentes(lab):
    h = lab.ops["op1"]
    k = lista_sin_via(lab, h)
    f = persona_confirma_en_portal(lab, k["exp_id"], k["fecha"], k["sucursal"])
    assert declarar(lab, h, k["rid"], f).status_code == 200
    _con_via(lab, k["rid"])                                         # más tarde, el portal ya tiene vía autorizada
    r = lab.c.post(f"/api/autorrelleno/reservaciones/{k['rid']}/folio-declarado/verificar", headers=h)
    assert r.status_code == 200, r.text
    b = r.json()
    assert b["reservacion"]["estado"] == "CONFIRMADA" and b["reservacion"]["folio"] == f
    assert b["declarado"]["estado"] == "VERIFICADA" and b["declarado"]["folio"] == f
    estado, dec, _ = marca(lab, k["rid"])
    assert estado == "CONFIRMADA" and dec["estado"] == "VERIFICADA" and dec["folio"] == f
    assert constancias(lab) == [(f, "VERIFICADA")]
    tl = tipos(lab, k["exp_id"])
    assert tl.index("FOLIO_DECLARADO") < tl.index("FOLIO_DECLARADO_VERIFICADA") <= tl.index("RESERVACION_CONFIRMADA") + 1
    with lab.db.session() as s:
        assert s.get(PlanElemento, k["elid"]).estado == "CONFIRMADO"
        assert s.get(Expediente, k["exp_id"]).estado == "RESERVACION_CONFIRMADA"
    # repetir la verificación no cambia nada ni duplica eventos
    r = lab.c.post(f"/api/autorrelleno/reservaciones/{k['rid']}/folio-declarado/verificar", headers=h)
    assert r.status_code == 200 and r.json()["declarado"]["estado"] == "VERIFICADA"
    assert tipos(lab, k["exp_id"]).count("FOLIO_DECLARADO_VERIFICADA") == 1


def test_verificacion_fallida_deja_discrepancia_en_ambos_lados_y_nada_confirmado(lab):
    h = lab.ops["op1"]
    k = lista_sin_via(lab, h)
    declarar(lab, h, k["rid"], "DIA-20991231-99999Z")
    _con_via(lab, k["rid"])
    r = lab.c.post(f"/api/autorrelleno/reservaciones/{k['rid']}/folio-declarado/verificar", headers=h)
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "FOLIO_INEXISTENTE", r.text
    estado, dec, _ = marca(lab, k["rid"])
    assert estado == "PREPARADA" and dec["estado"] == "DISCREPANCIA"
    assert constancias(lab) == [("DIA-20991231-99999Z", "DISCREPANCIA")]
    tl = tipos(lab, k["exp_id"])
    assert "FOLIO_DECLARADO_DISCREPANCIA" in tl and "RESERVACION_CONFIRMADA" not in tl
    nada_confirmado(lab, k)


def test_verificacion_interrumpida_por_el_portal_sigue_pendiente_con_el_intento_anotado(lab, monkeypatch):
    h = lab.ops["op1"]
    k = lista_sin_via(lab, h)
    declarar(lab, h, k["rid"], "ABC-1111")
    _con_via(lab, k["rid"])

    class SinRespuesta:
        def validar_folio(self, f):
            return f

        def verificar(self, *a, **kw):
            return SimpleNamespace(resultado=SimpleNamespace(tipo="SIN_RESPUESTA", codigo="TIMEOUT"))

    monkeypatch.setattr(cz.adaptadores, "obtener", lambda nombre: SinRespuesta())
    r = lab.c.post(f"/api/autorrelleno/reservaciones/{k['rid']}/folio-declarado/verificar", headers=h)
    assert r.status_code == 503 and r.json()["detail"]["codigo"] == "PORTAL_NO_RESPONDIO", r.text
    assert r.json()["detail"]["declarado"]["estado"] == fd.PENDIENTE
    estado, dec, _ = marca(lab, k["rid"])
    assert estado == "PREPARADA" and dec["estado"] == fd.PENDIENTE
    assert dec["ultimo_intento"]["resultado"] == "PORTAL_NO_RESPONDIO"
    assert constancias(lab) == [("ABC-1111", "DECLARADA")]
    tl = tipos(lab, k["exp_id"])
    assert "FOLIO_NO_VERIFICADO" in tl and "FOLIO_DECLARADO_SIN_VERIFICAR" in tl
    nada_confirmado(lab, k)


def test_verificacion_interrumpida_a_mitad_de_confirmar_no_deja_nada_a_medias(lab, monkeypatch):
    """Un fallo DENTRO de la transacción de confirmación (después del UPDATE de la reservación) revierte la
    confirmación y la marca VERIFICADA juntas: todo sigue pendiente y se puede volver a verificar."""
    h = lab.ops["op1"]
    k = lista_sin_via(lab, h)
    f = persona_confirma_en_portal(lab, k["exp_id"], k["fecha"], k["sucursal"])
    declarar(lab, h, k["rid"], f)
    _con_via(lab, k["rid"])
    original = ex_mod.confirmar

    def cae(*a, **kw):
        raise RuntimeError("proceso detenido a mitad de la confirmación")

    monkeypatch.setattr(ex_mod, "confirmar", cae)
    with pytest.raises(RuntimeError):
        fd.verificar(lab.db, usuario(lab), k["rid"], utcnow())
    estado, dec, _ = marca(lab, k["rid"])
    assert estado == "PREPARADA" and dec["estado"] == fd.PENDIENTE
    assert dec["ultimo_intento"]["resultado"] == "INTERRUMPIDA"
    assert constancias(lab) == [(f, "DECLARADA")]
    tl = tipos(lab, k["exp_id"])
    assert "RESERVACION_CONFIRMADA" not in tl and "FOLIO_DECLARADO_VERIFICADA" not in tl
    nada_confirmado(lab, k)
    monkeypatch.setattr(ex_mod, "confirmar", original)
    r = lab.c.post(f"/api/autorrelleno/reservaciones/{k['rid']}/folio-declarado/verificar", headers=h)
    assert r.status_code == 200 and r.json()["declarado"]["estado"] == "VERIFICADA", r.text
    assert constancias(lab) == [(f, "VERIFICADA")]


def test_estado_heredado_incoherente_se_reconcilia_al_verificar(lab):
    """Bases escritas por la versión anterior (constancia y confirmación en transacciones separadas): reservación
    CONFIRMADA con el folio declarado y constancia aún DECLARADA. «Verificar» la reconcilia sin hablar con el portal."""
    h = lab.ops["op1"]
    k = lista_sin_via(lab, h)
    declarar(lab, h, k["rid"], "ABC-1111")
    with lab.db.session() as s:
        r = s.get(Reservacion, k["rid"])
        r.estado, r.folio = "CONFIRMADA", "ABC-1111"
    r = lab.c.post(f"/api/autorrelleno/reservaciones/{k['rid']}/folio-declarado/verificar", headers=h)
    assert r.status_code == 200 and r.json()["reconciliada"] is True, r.text
    assert constancias(lab) == [("ABC-1111", "VERIFICADA")]
    assert marca(lab, k["rid"])[1]["estado"] == "VERIFICADA"


# ---------------------------------------------------------------- 6. otros caminos existentes
def test_una_operacion_pendiente_no_se_confirma_ni_se_duplica_por_otros_caminos(lab):
    h = lab.ops["op1"]
    k = lista_sin_via(lab, h)
    assert declarar(lab, h, k["rid"], "ABC-1111").status_code == 200

    def codigo(r):
        assert r.status_code == 409, r.text
        return r.json()["detail"].get("codigo")

    # «Registrar folio» con OTRO folio (aunque hubiera vía): no
    _con_via(lab, k["rid"])
    assert codigo(folio(lab, h, k["rid"], "OTRO-2222")) == "FOLIO_DECLARADO_DISTINTO"
    with lab.db.session() as s:
        s.get(Reservacion, k["rid"]).contrato = "portal_sin_api"
    # flujo clásico del portal (enviar datos): no
    r = lab.c.post(f"/api/reservaciones/{k['rid']}/enviar-datos", headers=h, json={"revisado": True})
    assert codigo(r) == "FOLIO_DECLARADO_PENDIENTE"
    # el operador no la descarta, ni por la reservación ni por el expediente
    assert codigo(lab.c.post(f"/api/reservaciones/{k['rid']}/cancelar", headers=h)) == "FOLIO_DECLARADO_PENDIENTE"
    assert codigo(lab.c.post(f"/api/expedientes/{k['exp_id']}/cancelar", headers=h)) == "FOLIO_DECLARADO_PENDIENTE"
    # devolverla al plan o a la cola (que el motor la volviera a reservar): no
    r = lab.c.post(f"/api/planificador/elementos/{k['elid']}/devolver", headers=h, json={"motivo": "prueba"})
    assert codigo(r) == "FOLIO_DECLARADO_PENDIENTE"
    assert codigo(lab.c.post(f"/api/ventanilla/atenciones/{k['aid']}/plan", headers=h, json={})) == \
        "FOLIO_DECLARADO_PENDIENTE"
    # confirmación asistida: no
    r = lab.c.post(f"/api/expedientes/{k['exp_id']}/asistida/abrir", headers=h)
    assert codigo(r) == "OPERACION_DE_FORMS"
    # el mantenimiento del motor no la descarta
    seguimiento.sincronizar(lab.db, utcnow())
    nada_confirmado(lab, k)
    # cerrar la atención «sin cita»: queda PENDIENTE (folio declarado), no vuelve a la cola ni libera el expediente
    r = lab.c.post(f"/api/ventanilla/atenciones/{k['aid']}/cerrar", headers=h,
                   json={"resultado": "SIN_DISPONIBILIDAD", "motivo": "prueba"})
    assert r.status_code == 200, r.text
    assert r.json()["estado"] == "PENDIENTE" and r.json()["resultado"] == "FOLIO_DECLARADO"
    assert r.json()["siguiente"]["clave"] == "folio_declarado"
    assert vt.resolver_pendientes(lab.db, utcnow()) == {"confirmadas": 0, "fallidas": 0}
    with lab.db.session() as s:
        r = s.get(Reservacion, k["rid"])
        assert r.estado == "PREPARADA" and r.viva_expediente_id == k["exp_id"]
        assert s.scalar(select(Atencion).where(Atencion.viva_expediente_id == k["exp_id"])) is not None
        assert len(list(s.scalars(select(Reservacion).where(Reservacion.expediente_id == k["exp_id"])))) == 1
    nada_confirmado(lab, k)
    assert constancias(lab) == [("ABC-1111", "DECLARADA")]


def test_atencion_pendiente_por_folio_declarado_se_resuelve_al_verificarse(lab):
    h = lab.ops["op1"]
    k = lista_sin_via(lab, h)
    f = persona_confirma_en_portal(lab, k["exp_id"], k["fecha"], k["sucursal"])
    declarar(lab, h, k["rid"], f)
    lab.c.post(f"/api/ventanilla/atenciones/{k['aid']}/cerrar", headers=h,
               json={"resultado": "SIN_DISPONIBILIDAD", "motivo": "prueba"})
    _con_via(lab, k["rid"])
    r = lab.c.post(f"/api/autorrelleno/reservaciones/{k['rid']}/folio-declarado/verificar", headers=h)
    assert r.status_code == 200, r.text
    assert vt.resolver_pendientes(lab.db, utcnow())["confirmadas"] == 1
    with lab.db.session() as s:
        a = s.get(Atencion, k["aid"])
        assert a.estado == "CONFIRMADA" and a.folio == f and a.viva_expediente_id is None


def test_un_administrador_puede_descartarla_y_la_constancia_impide_reutilizar_el_folio(lab):
    """Salida para un folio declarado por error: solo un administrador, y la constancia sigue (sin duplicados)."""
    h = lab.ops["op1"]
    k = lista_sin_via(lab, h)
    declarar(lab, h, k["rid"], "ABC-1111")
    r = lab.c.post(f"/api/reservaciones/{k['rid']}/cancelar", headers=lab.h)
    assert r.status_code == 200 and r.json()["estado"] == "CANCELADA", r.text
    assert constancias(lab) == [("ABC-1111", "DECLARADA")]
    r = lab.c.post(f"/api/autorrelleno/reservaciones/{k['rid']}/folio-declarado/verificar", headers=h)
    assert r.status_code == 409 and r.json()["detail"]["codigo"] == "ESTADO_NO_PERMITIDO"
