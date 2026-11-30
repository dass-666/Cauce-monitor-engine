"""E15 · API del panel «Jornada» (solo laboratorio): estado del día e iniciar / pausar / finalizar.

El resto de lo que muestra el panel sale de las API que ya existían (Estado de Cauce, Cola de Forms, Red): aquí solo
lo que faltaba. Controlar la jornada es de administradores y queda en la auditoría.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from .. import entorno
from ..db import Database, utcnow
from ..planificador import jornada as jo
from .deps import CurrentUser, current_user, get_db, require_admin

router = APIRouter(prefix="/api/jornada")


def _lab() -> None:
    if not entorno.lab_enabled():
        raise HTTPException(403, "El panel de jornada solo existe en el laboratorio.")


def _vivos(request: Request) -> dict:
    sup = getattr(request.app.state, "supervisor", None)
    return {k: o.estado() for k, o in list(sup.activos.items())} if sup is not None else {}


def _ciclo(request: Request) -> None:
    sup = getattr(request.app.state, "supervisor", None)
    if sup is not None:
        sup.ciclo(utcnow())


@router.get("")
def ver(request: Request, user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    _lab()
    return {**jo.resumen(db, utcnow(), _vivos(request)), "puede_controlar": bool(user.is_admin)}


def _accion(fn, request: Request, user, db) -> dict:
    _lab()
    try:
        r = fn(db, user.username, utcnow())
    except jo.ErrorJornada as e:
        raise HTTPException(e.http, e.mensaje) from e
    _ciclo(request)
    return r


@router.post("/iniciar")
def iniciar(request: Request, user: CurrentUser = Depends(require_admin), db: Database = Depends(get_db)):
    return _accion(jo.iniciar, request, user, db)


@router.post("/pausar")
def pausar(request: Request, user: CurrentUser = Depends(require_admin), db: Database = Depends(get_db)):
    return _accion(jo.pausar, request, user, db)


@router.post("/finalizar")
def finalizar(request: Request, user: CurrentUser = Depends(require_admin), db: Database = Depends(get_db)):
    return _accion(jo.finalizar, request, user, db)
