"""E15 · Jornada: iniciar, pausar y finalizar el día de trabajo desde una pantalla.

No es otro motor: usa el plan diario que ya existía (`planes_diarios`, uno por fecha) y las configuraciones de los
observadores. El estado del plan pasa a significar el de la jornada:

  sin plan   → SIN_INICIAR
  ABIERTO    → EN_CURSO
  PAUSADO    → EN_PAUSA      (se detiene la observación; no se prepara ningún formulario nuevo)
  CERRADO    → FINALIZADA    (igual que la pausa; «Iniciar» la reabre el mismo día)

Al pausar o finalizar, solo se detienen los observadores que estaban ACTIVOS, y se marcan con «jornada:» para que al
reanudar vuelvan exactamente esos (con su frecuencia autorizada). Lo que una persona detuvo o lo que se detuvo por fallos
no se reactiva nunca desde aquí. Una página observada externa solo se reanuda si su autorización sigue vigente.
Nada de esto cambia la modalidad de Forms: sigue supervisada (la automática, apagada).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select

from .. import security
from ..captura import zona
from ..models import ObservacionEvento, ObservadorConfig, PlanDiario, PlanElemento
from . import plan as pl

EN_CURSO, EN_PAUSA, FINALIZADA, SIN_INICIAR = "EN_CURSO", "EN_PAUSA", "FINALIZADA", "SIN_INICIAR"
_DE_PLAN = {"ABIERTO": EN_CURSO, "PAUSADO": EN_PAUSA, "CERRADO": FINALIZADA}
MARCA = "jornada:"


class ErrorJornada(Exception):
    def __init__(self, http: int, mensaje: str):
        super().__init__(mensaje)
        self.http, self.mensaje = http, mensaje


def _naive(now: datetime) -> datetime:
    return now.replace(tzinfo=None) if now.tzinfo else now


def _plan_hoy(s, now: datetime) -> PlanDiario | None:
    return s.scalar(select(PlanDiario).where(PlanDiario.fecha_jornada == zona.hoy(now)))


def estado_hoy(db, now: datetime) -> str:
    with db.session() as s:
        p = _plan_hoy(s, now)
        return SIN_INICIAR if p is None else _DE_PLAN.get(p.estado, EN_CURSO)


def exigir_en_curso(db, now: datetime) -> None:
    """Puerta para preparar formularios: con la jornada en pausa o finalizada no se prepara nada nuevo.
    Sin plan para hoy no se impide nada (el laboratorio funciona igual que antes de existir el panel)."""
    e = estado_hoy(db, now)
    if e == EN_PAUSA:
        raise ErrorJornada(409, "La jornada está en pausa: reanúdela desde «Jornada» antes de preparar formularios.")
    if e == FINALIZADA:
        raise ErrorJornada(409, "La jornada de hoy está finalizada: iníciela de nuevo desde «Jornada» para seguir.")


def _pausar_observacion(s, usuario: str, now: datetime, motivo: str) -> int:
    from .observador import ACTIVO, DETENIDO
    n = 0
    for c in s.scalars(select(ObservadorConfig).where(ObservadorConfig.activo.is_(True), ObservadorConfig.estado == ACTIVO)):
        c.activo, c.estado, c.motivo, c.updated_at = False, DETENIDO, f"{MARCA} {motivo} ({usuario})"[:200], now
        n += 1
    return n


def _reanudar_observacion(s, now: datetime) -> tuple[int, list[str]]:
    from . import fuentes_web as fw
    from .observador import ACTIVO, DETENIDO
    n, sin_autorizacion = 0, []
    for c in s.scalars(select(ObservadorConfig).where(ObservadorConfig.activo.is_(False), ObservadorConfig.estado == DETENIDO,
                                                      ObservadorConfig.motivo.like(MARCA + "%"))):
        if c.url:
            try:
                fw.validar_url(c.url, c.autorizacion, hoy=zona.hoy(now))
            except fw.FuenteInvalida as e:
                c.motivo = f"no se reanuda: {e.mensaje}"[:200]
                sin_autorizacion.append(c.clave)
                continue
        c.activo, c.estado, c.motivo, c.updated_at = True, ACTIVO, "", now
        n += 1
    return n, sin_autorizacion


def iniciar(db, usuario: str, now: datetime) -> dict:
    now = _naive(now)
    with db.session() as s:
        p = _plan_hoy(s, now)
        anterior = None if p is None else p.estado
    if anterior is None:
        try:
            pl.crear(db, zona.hoy(now), usuario, now)
        except pl.ErrorPlan as e:
            if e.http != 409:                       # otra petición lo creó a la vez: se sigue con ese
                raise ErrorJornada(e.http, e.mensaje) from e
    elif anterior == "ABIERTO":
        raise ErrorJornada(409, "La jornada ya está en curso.")
    with db.session() as s:
        p = _plan_hoy(s, now)
        p.estado, p.updated_at = "ABIERTO", now
        n, sin = _reanudar_observacion(s, now)
        security.audit(s, usuario, "jornada_iniciada" if anterior is None else "jornada_reanudada", p.fecha_jornada.isoformat(),
                       {"antes": anterior, "observadores_reanudados": n, "sin_autorizacion": sin})
    return {"estado": EN_CURSO, "observadores_reanudados": n, "sin_autorizacion": sin}


def _detener(db, usuario: str, now: datetime, nuevo: str, accion: str, texto: str) -> dict:
    now = _naive(now)
    with db.session() as s:
        p = _plan_hoy(s, now)
        if p is None:
            raise ErrorJornada(409, "La jornada de hoy no se ha iniciado.")
        if p.estado == nuevo:
            raise ErrorJornada(409, "La jornada ya está " + ("en pausa." if nuevo == "PAUSADO" else "finalizada."))
        if nuevo == "PAUSADO" and p.estado == "CERRADO":
            raise ErrorJornada(409, "La jornada ya está finalizada.")
        antes = p.estado
        p.estado, p.updated_at = nuevo, now
        n = _pausar_observacion(s, usuario, now, texto)
        security.audit(s, usuario, accion, p.fecha_jornada.isoformat(), {"antes": antes, "observadores_detenidos": n})
    return {"estado": _DE_PLAN[nuevo], "observadores_detenidos": n}


def pausar(db, usuario: str, now: datetime) -> dict:
    return _detener(db, usuario, now, "PAUSADO", "jornada_pausada", "pausa de la jornada")


def finalizar(db, usuario: str, now: datetime) -> dict:
    return _detener(db, usuario, now, "CERRADO", "jornada_finalizada", "jornada finalizada")


def resumen(db, now: datetime, vivos: dict | None = None) -> dict:
    """Lo que el panel necesita y no daba ya otra API: estado de la jornada, plan, observación y disponibilidad
    detectada (sin datos de personas)."""
    from . import fuentes_web as fw
    from .observador import ACTIVO, DETENIDO_POR_FALLOS
    now = _naive(now)
    vivos = vivos or {}
    with db.session() as s:
        p = _plan_hoy(s, now)
        plan = None
        if p is not None:
            por = dict(s.execute(select(PlanElemento.estado, func.count()).where(PlanElemento.plan_id == p.id)
                                 .group_by(PlanElemento.estado)).all())
            plan = {"id": p.id, "capacidad": p.capacidad, "por_estado": por,
                    "vivos": sum(n for e, n in por.items() if e in pl.VIVOS)}
        fuentes = []
        for c in s.scalars(select(ObservadorConfig).order_by(ObservadorConfig.clave)):
            v = vivos.get(c.clave) or {}
            sit = ("OBSERVANDO" if c.activo and c.estado == ACTIVO else
                   "EN_PAUSA" if (c.motivo or "").startswith(MARCA) else
                   "FALLO" if c.estado == DETENIDO_POR_FALLOS else "DETENIDA")
            fuentes.append({"clave": c.clave, "nombre": c.clave[len(fw.PREFIJO):] if c.url and c.clave.startswith(fw.PREFIJO) else c.clave,
                            "tipo": "pagina" if c.url else "calendario", "sucursal": c.sucursal, "tramite": c.tramite,
                            "situacion": sit, "estrategia": c.estrategia, "ultimo_latido": v.get("ultimo_latido"),
                            "motivo": c.motivo if sit in ("FALLO", "DETENIDA") else None})
        desde = now - timedelta(hours=24)
        ev = [{"fecha": e.fecha, "sucursal": e.sucursal, "tramite": e.tramite, "unidades": e.unidades,
               "consumo": e.consumo, "detectado_en": e.detectado_en.isoformat() + "Z"}
              for e in s.scalars(select(ObservacionEvento).where(ObservacionEvento.tipo == "DIA_DISPONIBLE",
                                                                 ObservacionEvento.registrado_en >= desde)
                                 .order_by(ObservacionEvento.id.desc()).limit(12))]
        # sucursales conocidas (para asignarlas sin escribirlas de memoria): las que vieron las fuentes y las de los observadores
        sucursales = sorted({x for x in s.scalars(select(ObservacionEvento.sucursal).where(ObservacionEvento.registrado_en >= now - timedelta(days=30))
                                                 .distinct().limit(100)) if x}
                            | {c["sucursal"] for c in fuentes if c.get("sucursal")})
        n24 = s.scalar(select(func.count()).select_from(ObservacionEvento).where(
            ObservacionEvento.tipo == "DIA_DISPONIBLE", ObservacionEvento.registrado_en >= desde)) or 0
    return {"fecha": zona.hoy(now).isoformat(),
            "estado": SIN_INICIAR if p is None else _DE_PLAN.get(p.estado, EN_CURSO),
            "plan": plan, "fuentes": fuentes, "sucursales": sucursales,
            "disponibilidad": {"ultimas_24h": n24, "recientes": ev}}
