"""E14 · «Estado de Cauce»: una sola pantalla con el estado de los tres motores (solo laboratorio).

Reúne lo que ya existía en pantallas separadas, sin duplicar su lógica: Monitor (este proceso), Network Engine (la copia
en memoria de /api/red), el puesto Forms (perfiles, modalidad y operaciones por revisar), el aislamiento (puesto
aislado y vigencia de la firma), los expedientes pendientes y lo que necesita a una persona. Nunca valores de
expedientes ni credenciales: cuentas, estados y códigos. Cada parte falla por separado: si un motor no responde, se dice
cuál y el resto se muestra.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select

from .. import entorno
from ..db import Database
from ..version import VERSION
from .deps import CurrentUser, current_user, get_db

router = APIRouter(prefix="/api/cauce")

POR_REVISAR_FORMS = ("incierta", "interrumpida", "revisada", "en_curso")


def _red(request: Request) -> dict:
    svc = getattr(request.app.state, "red", None)
    if svc is None:
        return {"estado": getattr(request.app.state, "red_razon", None) or "no_configurado", "internet": None,
                "interfaces": None, "origen": None, "requieren_persona": 0}
    d = svc.estado()
    ses = d.get("sesiones") or {}
    return {"estado": d.get("network_engine"), "internet": d.get("internet"), "degradada": bool(d.get("degradada")),
            "interfaces": d.get("resumen_interfaces"), "origen": d.get("origen_datos"),
            "antiguedad_s": d.get("antiguedad_s"), "requieren_persona": int(ses.get("requieren_persona") or 0)}


def _forms() -> dict:
    from ..autorrelleno import puesto_forms as pf
    st = pf.estado()
    out = {"disponible": bool(st.get("disponible")), "motivo": st.get("motivo"), "modalidad": st.get("modalidad"),
           "url": st.get("url"), "perfiles": [], "aprobados": 0, "operaciones": None}
    if not out["disponible"]:
        return out
    out["perfiles"] = [{"archivo": p.get("archivo"), "nombre": p.get("nombre"), "estado": p.get("estado")}
                       for p in st.get("perfiles") or []]
    out["aprobados"] = sum(1 for p in out["perfiles"] if p["estado"] == "aprobado")
    try:
        cod, d = pf._pedir("GET", "/api/operaciones")
        if cod == 200 and isinstance(d, dict):
            ops = [o for o in d.get("operaciones") or [] if isinstance(o, dict)]
            por = {}
            for o in ops:
                por[str(o.get("estado"))] = por.get(str(o.get("estado")), 0) + 1
            pend = [o for o in ops if o.get("estado") in POR_REVISAR_FORMS and o.get("situacion") != "cerrada"]
            out["operaciones"] = {"total": len(ops), "por_estado": por, "por_revisar": len(pend),
                                  "ids_por_revisar": [str(o.get("id"))[:40] for o in pend[:10]]}
    except pf.Negado as e:
        out["operaciones_error"] = e.codigo
    return out


def _aislamiento() -> dict:
    from ..autorrelleno import puesto_seguro as ps
    return ps.estado()


def _expedientes(db: Database, user) -> dict:
    from ..captura import expedientes as ex
    from ..models import Expediente, Reservacion
    with db.session() as s:
        base = ex.consulta_visible(user).subquery()
        por = dict(s.execute(select(base.c.estado, func.count()).group_by(base.c.estado)).all())
        inciertas = 0
        if user.is_admin:
            inciertas = s.scalar(select(func.count()).select_from(Reservacion)
                                 .where(Reservacion.estado.in_(("EN_VERIFICACION", "CONFIRMANDO")))) or 0
        _ = Expediente
    activos = sum(n for e, n in por.items() if e in ex.ACTIVOS)
    return {"por_estado": por, "activos": activos, "en_revision": por.get(ex.REVISION, 0),
            "reservaciones_inciertas": inciertas}


def _recuperacion(db: Database) -> dict:
    from .. import recuperacion
    try:
        with db.session() as s:
            r = recuperacion.evaluar(s)
        return {"bloqueado": bool(r.get("bloqueado")), "motivos": [m.get("codigo") for m in r.get("motivos") or []],
                "pendientes": len([d for d in r.get("discrepancias") or [] if not d.get("reconocida")])}
    except Exception as e:  # noqa: BLE001 - la pantalla lo dice; la puerta real falla cerrada por su cuenta
        return {"bloqueado": True, "motivos": ["ERROR_VERIFICACION"], "error": type(e).__name__}


NODO_MAL = {"desconectado": "no responde", "rechazado": "responde pero rechaza la credencial o la consulta"}


def _nodos() -> dict:
    """E25: los nodos remotos en el mismo resumen que los motores (sin IP ni credenciales): publicador y disponibilidad."""
    from ..red_lectura import continuidad as rc
    v = rc.nodos()
    if not v.get("motor_responde"):
        return {"configurado": False, "motivo": v.get("motivo")}
    nodos = [{"id": n.get("id"), "nombre": n.get("name") or n.get("id"),
              "disponibilidad": ((n.get("availability") or {}).get("display") or n.get("state")),
              "consultas_activas": bool((n.get("queries") or {}).get("active"))} for n in v.get("nodes") or []]
    f = v.get("fleet") or {}
    enlaces = [ln for n in v.get("nodes") or [] for ln in ((n.get("links") or {}).get("links") or [])]
    return {"configurado": bool(v.get("configured")), "publicador": v.get("publisher"), "antiguo": bool(v.get("stale")),
            "antiguedad_s": v.get("age_s"), "nodos": nodos,
            # E27 (con un Network Engine anterior quedan vacíos)
            "domicilios": len([x for x in v.get("locations") or [] if x.get("id") != "sin_ubicacion"]),
            "conexiones": len(enlaces),
            "conexiones_caidas": len([x for x in enlaces if x.get("state") in ("sin_internet", "sin_enlace")]),
            "servicios_restringidos": list(f.get("blocked_services") or []),
            "inciertas": int(f.get("uncertain_operations") or 0), "pausa_general": bool(f.get("paused_all"))}


def _parte(nombre: str, fn, *a) -> dict:
    try:
        return fn(*a)
    except Exception as e:  # noqa: BLE001 - una parte que falla no tumba la pantalla
        return {"error": type(e).__name__, "parte": nombre}


def _atencion(r: dict) -> list[dict]:
    """Lo que necesita a una persona, en claro y por orden de urgencia. Cada elemento lleva a su pantalla."""
    out = []

    def add(nivel, texto, ir=None):
        out.append({"nivel": nivel, "texto": texto, "ir": ir})
    rec, red, forms, ais, exp = r["recuperacion"], r["red"], r["forms"], r["aislamiento"], r["expedientes"]
    if rec.get("bloqueado"):
        add("grave", "Las operaciones con el portal están bloqueadas: hay una recuperación pendiente de conciliar.", "recuperacion")
    if exp.get("reservaciones_inciertas"):
        add("grave", f"{exp['reservaciones_inciertas']} confirmación(es) de cita con resultado incierto: no se repiten "
            "solas; se resuelven preguntando al portal.", "supervision")
    ops = forms.get("operaciones") or {}
    if ops.get("por_revisar"):
        add("grave", f"{ops['por_revisar']} envío(s) de formulario con resultado incierto o interrumpido en Forms: "
            "revíselos en Forms antes de volver a enviar nada.", None)
    if red.get("requieren_persona"):
        add("aviso", f"{red['requieren_persona']} sesión(es) de navegador interrumpidas según Network Engine.", "red")
    if red.get("estado") not in ("disponible", "no_configurado", "desactivado", None):
        add("aviso", "Network Engine no responde o no está al día: el estado de la red es desconocido.", "red")
    elif red.get("internet") == "NO_DISPONIBLE":
        add("grave", "Sin conexión utilizable según Network Engine.", "red")
    f = ais.get("firma") or {}
    if ais.get("exigido"):
        if not f.get("valida"):
            add("grave", "La firma del aislamiento no es válida o venció: el puesto Forms aislado no se puede abrir "
                f"({', '.join(f.get('fallos') or [])}).", "cauce")
        elif (f.get("dias_restantes") or 0) <= 5:
            add("aviso", f"La firma del aislamiento vence en {f.get('dias_restantes')} día(s): habrá que repetir la "
                "verificación y firmar de nuevo.", "cauce")
        if ais.get("estado") == "DETENIDO" and (ais.get("ultimo_fin") or {}).get("motivo") not in (
                None, "DETENIDO_POR_USUARIO", "MONITOR_SE_APAGA"):
            add("aviso", "El puesto Forms aislado se cerró: " + str(ais["ultimo_fin"]["motivo"]) + ".", "cauce")
    if not forms.get("disponible") and "error" not in forms:
        if ais.get("estado") == "ACTIVO":
            add("grave", "El puesto Forms aislado consta abierto, pero Forms no responde como debe: "
                + str(forms.get("motivo") or "sin detalle") + " Ciérrelo y ábralo de nuevo.", "cauce")
        elif not ais.get("exigido") or ais.get("estado") != "DETENIDO":
            add("aviso", "Forms no está disponible: " + str(forms.get("motivo") or "sin detalle"), "cauce")
    nod = r.get("nodos") or {}
    if nod.get("configurado") and nod.get("nodos"):
        if nod.get("antiguo") or nod.get("publicador") != "activo":
            mins = int((nod.get("antiguedad_s") or 0) // 60)
            add("grave", f"Los nodos remotos no se actualizan (publicador {nod.get('publicador') or 'desconocido'}"
                + (f", hace {mins} min" if mins else "") + "): lo que se ve de ellos es antiguo. Para reanudarlo: en el "
                "panel de Cauce, «Detener todo» y después «Iniciar (mediciones reales)».", "jornada")
        else:
            for n in nod["nodos"]:
                if n.get("disponibilidad") in NODO_MAL:
                    add("aviso", f"El nodo «{n['nombre']}» {NODO_MAL[n['disponibilidad']]}: sus consultas no se "
                        "ejecutan hasta que vuelva.", "jornada")
        # E27: estas alertas valen aunque el publicador esté parado (son hechos registrados, no mediciones)
        if nod.get("inciertas"):
            add("grave", f"{nod['inciertas']} consulta(s) de nodos con resultado incierto: no se reenviaron. "
                "Revíselas en Network Engine → Conexiones antes de repetir nada.", "jornada")
        for s in nod.get("servicios_restringidos") or []:
            add("aviso", f"El servicio «{s}» respondió con una restricción (403/429/CAPTCHA): está en pausa para TODOS "
                "los nodos y conexiones; no se intenta por otra conexión.", "jornada")
        if nod.get("pausa_general"):
            add("info", "Las consultas de todos los nodos están en pausa general (decisión del administrador).", "jornada")
    if exp.get("en_revision"):
        add("info", f"{exp['en_revision']} expediente(s) en revisión.", "expedientes")
    return out


@router.get("/resumen")
def resumen(request: Request, user: CurrentUser = Depends(current_user), db: Database = Depends(get_db)):
    if not entorno.lab_enabled():
        return {"laboratorio": False}
    sch = getattr(request.app.state, "scheduler", None)
    r = {"laboratorio": True, "hora": datetime.now(timezone.utc).isoformat(timespec="seconds"),
         "monitor": {"estado": "en_marcha", "version": VERSION, "planificador": bool(sch)},
         "red": _parte("red", _red, request), "forms": _parte("forms", _forms),
         "aislamiento": _parte("aislamiento", _aislamiento), "expedientes": _parte("expedientes", _expedientes, db, user),
         "recuperacion": _parte("recuperacion", _recuperacion, db), "nodos": _parte("nodos", _nodos)}
    r["atencion"] = _parte("atencion", _atencion, r) if not any("error" in (r[k] or {}) for k in
                                                                 ("red", "forms", "aislamiento", "expedientes")) else []
    dp = getattr(request.app.state, "destino_portal", None) or {}
    if dp and not dp.get("permitido"):          # E25: planificador sin activar por destino del portal sin confirmar
        r["monitor"]["planificador_en_espera"] = dp.get("explicacion")
        r.setdefault("atencion", []).append({"nivel": "aviso", "ir": None, "texto": dp.get("explicacion")})
    for k in ("red", "forms", "aislamiento", "expedientes"):
        if "error" in (r[k] or {}):
            r.setdefault("atencion", []).append({"nivel": "aviso", "ir": None,
                                                 "texto": f"No se pudo leer el estado de «{k}» ({r[k]['error']})."})
    return r
