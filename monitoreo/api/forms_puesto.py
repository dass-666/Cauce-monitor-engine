"""E12 · API: preparar un expediente de Monitor en el puesto Forms del laboratorio (ver autorrelleno/puesto_forms.py)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ..autorrelleno import puesto_forms as pf
from ..db import Database, utcnow
from .deps import CurrentUser, current_user, get_db

router = APIRouter(prefix="/api")


class PrepararIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    perfil: str = Field(min_length=1, max_length=40)
    por_etapas: bool = False          # E14: formulario de varias etapas
    solo_verificar: bool = False      # E15: Ventanilla, comprobar los datos con la página del portal sin dejar envío


@router.get("/forms-puesto")
def estado(user: CurrentUser = Depends(current_user)):
    return pf.estado()


@router.post("/expedientes/{eid}/forms-puesto/preparar")
def preparar(eid: int, body: PrepararIn, request: Request, user: CurrentUser = Depends(current_user),
             db: Database = Depends(get_db)):
    from ..planificador import jornada as jo
    try:
        jo.exigir_en_curso(db, utcnow())
    except jo.ErrorJornada as e:
        raise HTTPException(e.http, {"codigo": "JORNADA_DETENIDA", "mensaje": e.mensaje}) from e
    try:
        return pf.preparar(db, eid, body.perfil, user, utcnow(), ip=request.client.host if request.client else "",
                           por_etapas=body.por_etapas, solo_verificar=body.solo_verificar)
    except pf.Negado as e:
        raise HTTPException(e.status, {"codigo": e.codigo, "mensaje": e.mensaje}) from e


class EnviarIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    frase: str = Field(min_length=1, max_length=20)


@router.post("/expedientes/{eid}/forms-puesto/enviar")
def enviar(eid: int, body: EnviarIn, request: Request, user: CurrentUser = Depends(current_user),
           db: Database = Depends(get_db)):
    """E15: confirmación supervisada (la persona escribe ENVIAR) del expediente que Forms tiene preparado."""
    try:
        return pf.enviar(db, eid, body.frase, user, utcnow(), ip=request.client.host if request.client else "")
    except pf.Negado as e:
        raise HTTPException(e.status, {"codigo": e.codigo, "mensaje": e.mensaje}) from e


class DominioIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dominio: str = Field(min_length=4, max_length=253)
    ref: str = Field(min_length=3, max_length=64)
    documento_sha256: str = Field(min_length=64, max_length=64)
    vigente_hasta: str = Field(min_length=10, max_length=10)


def _admin_lab(user):
    from .. import entorno
    if not user.is_admin:
        raise HTTPException(403, "Solo un administrador gestiona los dominios autorizados.")
    if not entorno.lab_enabled():
        raise HTTPException(403, "Solo en el laboratorio.")


@router.get("/forms-puesto/dominios")
def dominios(user: CurrentUser = Depends(current_user)):
    """E15: dominios externos expresamente autorizados (proxy del puesto aislado, Forms y fuentes observadas)."""
    import os
    from ..autorrelleno import puesto_seguro as ps
    _admin_lab(user)
    return {"dominios": ps.autorizaciones(dict(os.environ))}


@router.post("/forms-puesto/dominios", status_code=201)
def autorizar_dominio(body: DominioIn, request: Request, user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    import os
    from .. import security
    from ..autorrelleno import puesto_seguro as ps
    _admin_lab(user)
    try:
        r = ps.autorizar_dominio(dict(os.environ), body.dominio, body.ref, body.documento_sha256, body.vigente_hasta, user.username)
    except ps.DominioInvalido as e:
        raise HTTPException(422, str(e)) from e
    with db.session() as s:
        security.audit(s, user.username, "dominio_autorizado", r["dominio"], {"ref": r["ref"], "vigente_hasta": r["vigente_hasta"]},
                       ip=request.client.host if request.client else "")
    return r


@router.delete("/forms-puesto/dominios/{dominio}")
def retirar_dominio(dominio: str, request: Request, user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    import os
    from .. import security
    from ..autorrelleno import puesto_seguro as ps
    _admin_lab(user)
    try:
        ok = ps.retirar_dominio(dict(os.environ), dominio)
    except ps.DominioInvalido as e:
        raise HTTPException(422, str(e)) from e
    if not ok:
        raise HTTPException(404, "Ese dominio no está autorizado.")
    with db.session() as s:
        security.audit(s, user.username, "dominio_retirado", dominio.lower(), {}, ip=request.client.host if request.client else "")
    return {"retirado": dominio.lower()}


@router.get("/forms-puesto/cola")
def cola(ids: str = "", user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    try:
        lista = [int(x) for x in ids.split(",") if x.strip().isdigit()]
        return pf.cola(db, user, lista)
    except pf.Negado as e:
        raise HTTPException(e.status, {"codigo": e.codigo, "mensaje": e.mensaje}) from e


@router.post("/expedientes/{eid}/forms-puesto/conciliar")
def conciliar(eid: int, request: Request, user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    try:
        return pf.conciliar(db, eid, user, utcnow(), ip=request.client.host if request.client else "")
    except pf.Negado as e:
        raise HTTPException(e.status, {"codigo": e.codigo, "mensaje": e.mensaje}) from e


# ------------------------------------------------------------------------------------------- E14: puesto aislado
def _seguro():
    from ..autorrelleno import puesto_seguro   # perezoso: fuera del laboratorio no se importa nada del lanzamiento
    return puesto_seguro


def _admin(user: CurrentUser) -> None:
    if not user.is_admin:
        raise HTTPException(403, {"codigo": "SOLO_ADMINISTRADOR",
                                  "mensaje": "Solo un administrador abre o cierra el puesto aislado."})


@router.get("/forms-puesto/seguro")
def seguro_estado(user: CurrentUser = Depends(current_user)):
    return _seguro().estado()


@router.post("/forms-puesto/seguro/arrancar")
def seguro_arrancar(user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    _admin(user)
    ps = _seguro()
    try:
        return ps.arrancar(db, user.username)
    except ps.Negado as e:
        raise HTTPException(e.status, {"codigo": e.codigo, "mensaje": e.mensaje}) from e


@router.post("/forms-puesto/seguro/detener")
def seguro_detener(user: CurrentUser = Depends(current_user)):
    _admin(user)
    return _seguro().detener()


@router.post("/forms-puesto/seguro/abrir")
def seguro_abrir(request: Request, user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    """Entrega a quien ya inició sesión en Monitor la dirección de Forms con su testigo (queda auditado quién la pidió)."""
    from .. import security
    url = _seguro().url_interfaz()
    if url is None:
        raise HTTPException(409, {"codigo": "PUESTO_NO_AISLADO", "mensaje": "El puesto Forms aislado no está abierto."})
    with db.session() as s:
        security.audit(s, user.username, "puesto_seguro_interfaz_abierta", "forms_puesto", {},
                       ip=request.client.host if request.client else "")
    return {"url": url}
