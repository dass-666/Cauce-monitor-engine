"""E25 · Asistente de validaciones físicas A–G (solo laboratorio, administradores).

Reúne en una pantalla las siete comprobaciones físicas pendientes: qué hacer, quién lo hace y qué cuenta como «pasa».
Reutiliza lo que Monitor ya lee de Network Engine (interfaces, continuidad y nodos remotos, siempre en SOLO LECTURA): cada
«lectura» guarda una foto de ese estado con su hora. Las pruebas que dependen de otro equipo (servidor de validación,
hora de inicio de sesión de Ronaldo) admiten una evidencia pegada por la persona.

Regla: el veredicto lo calcula el programa a partir de las evidencias guardadas, con criterios fijos. No hay ninguna forma de
marcar una prueba como aprobada a mano, y sin evidencia el estado es «SIN EVIDENCIA». No ejecuta nada en la red, en
Windows ni en los nodos: solo lee y anota. Sin IP, credenciales ni datos de expedientes.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import entorno, security
from ..config import settings
from .deps import CurrentUser, client_ip, get_db, require_admin

router = APIRouter(prefix="/api/validaciones-fisicas")
_lock = threading.Lock()
MAX_LECTURAS = 400            # E y F registran cada 5 s durante 15 min = 180
MAX_EVIDENCIA = 20000
A_SEPARACION_S = 300          # A: dos lecturas separadas al menos 5 min
G_TOLERANCIA_S = 120

PRUEBAS: dict[str, dict] = {
    "A": {"titulo": "MSI solo con Ethernet", "quien": "Diego, delante de la MSI",
          "pasos": ["Conecte el cable de red. Apague el Wi‑Fi desde la bandeja y desconecte el teléfono.",
                    "Pulse «Tomar lectura». Espere al menos 5 minutos sin tocar nada y tome otra lectura."],
          "criterio": "En todas las lecturas: Ethernet disponible, Wi‑Fi y teléfono sin servicio, internet disponible, y "
                      "ninguna pérdida de Ethernet entre la primera y la última (al menos 5 min).",
          "modo": "lecturas"},
    "B": {"titulo": "MSI con Wi‑Fi y teléfono por USB", "quien": "Diego, delante de la MSI",
          "pasos": ["Desconecte el cable de red. Wi‑Fi encendido y teléfono por USB con el anclaje activo.",
                    "Espere a que «Red» muestre los dos enlaces y pulse «Tomar lectura»."],
          "criterio": "Una lectura con Wi‑Fi y teléfono disponibles a la vez, Ethernet sin servicio e internet disponible.",
          "modo": "lecturas"},
    "C": {"titulo": "Conmutación y vuelta al enlace principal", "quien": "Diego, delante de la MSI",
          "pasos": ["Con la situación de B: lectura «antes».",
                    "Apague el Wi‑Fi. Cuando «Red» lo muestre caído, lectura «durante».",
                    "Encienda el Wi‑Fi. Cuando vuelva, lectura «después»."],
          "criterio": "Antes: Wi‑Fi disponible. Durante: Wi‑Fi sin servicio, teléfono disponible e internet disponible. "
                      "Después: Wi‑Fi disponible de nuevo e internet disponible. En ese orden.",
          "modo": "momentos", "momentos": ["antes", "durante", "despues"]},
    "D": {"titulo": "Continuidad del túnel hasta el servidor propio", "quien": "Diego + Ronaldo (servidor de validación)",
          "pasos": ["Ronaldo abre el servidor de validación (encargo §5), que solo admite a la MSI.",
                    "Abra en la MSI la página de sesión del servidor y repita la conmutación de C.",
                    "Pegue aquí el informe de la sesión (GET /session-report?sid=…) y, si lo hay, /stats.",
                    "Si el cortafuegos de Windows bloqueó el servidor, escriba BLOQUEADO y el motivo."],
          "criterio": "El informe muestra latidos recibidos y 0 recargas de la página (la sesión no se perdió). Si se "
                      "pega /stats, cada clave de escritura cuenta exactamente 1.",
          "modo": "evidencia"},
    "E": {"titulo": "Desconexión larga y recuperación del agente remoto", "quien": "Ronaldo, por llamada (encargo §4)",
          "pasos": ["Pulse «Registrar 15 min» ANTES de que Ronaldo cierre el agente.",
                    "Ronaldo cierra el agente y lo vuelve a abrir a los 3 minutos.",
                    "Deje esta pantalla abierta hasta que el nodo vuelva a «Disponible»."],
          "criterio": "Con el publicador al día en todo el registro: el nodo pasa a «Desconectado» y después a "
                      "«Recuperado» o «Disponible».",
          "modo": "registro"},
    "F": {"titulo": "Interrupción breve observada", "quien": "Ronaldo, por llamada (encargo §4, paso 3)",
          "pasos": ["Pulse «Registrar 15 min» antes del cierre corto.",
                    "Ronaldo cierra el agente y lo abre a los 5 segundos."],
          "criterio": "Con el publicador al día: se ve un fallo puntual («Degradado» o «Sin confirmar»), nunca "
                      "«Desconectado», y el nodo termina «Disponible».",
          "modo": "registro"},
    "G": {"titulo": "Arranque automático en el próximo inicio de sesión de Ronaldo", "quien": "Ronaldo, cuando le toque",
          "pasos": ["Ronaldo inicia sesión en su PC con normalidad, sin abrir nada a mano, y dice la hora exacta.",
                    "Escriba aquí esa hora (AAAA-MM-DD HH:MM, hora de la MSI) y pulse «Tomar lectura»."],
          "criterio": "Lectura posterior a la hora indicada con el publicador al día y el nodo disponible desde esa hora "
                      f"(±{G_TOLERANCIA_S // 60} min): el agente arrancó solo con el inicio de sesión.",
          "modo": "evidencia+lectura"},
}


def _archivo() -> Path:
    return Path(settings.data_dir) / "validaciones_fisicas.json"


def _cargar() -> dict:
    try:
        d = json.loads(_archivo().read_text("utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _guardar(d: dict) -> None:
    p = _archivo()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
    tmp.replace(p)


def _registro(d: dict, pid: str) -> dict:
    return d.setdefault(pid, {"lecturas": [], "evidencias": [], "intentos": []})


# ------------------------------------------------------------------------------------------------ lectura (solo lectura)
def _norm(s: Any) -> str:
    return str(s or "").lower()


def _clase(i: dict) -> str | None:
    t = _norm(i.get("tipo")) + " " + _norm(i.get("nombre"))
    if "wi" in t and "fi" in t:
        return "wifi"
    if "tel" in t or "anclaje" in t or "usb" in t:
        return "telefono"
    if "ethernet" in t or "cable" in t:
        return "ethernet"
    return None


def tomar_lectura(request: Request) -> dict:
    """Foto de lo que Monitor ya lee de Network Engine. Sin IP ni credenciales."""
    svc = getattr(request.app.state, "red", None)
    red = svc.estado() if svc is not None else {"network_engine": getattr(request.app.state, "red_razon", None)}
    enlaces: dict[str, str] = {}
    for i in red.get("interfaces") or []:
        c = _clase(i)
        if c:
            # «disponible» si alguna interfaz de esa clase lo está (puede haber varias del mismo tipo)
            v = "disponible" if i.get("disponible") else "sin_servicio"
            if enlaces.get(c) != "disponible":
                enlaces[c] = v
    perdidas = [{"ts": e.get("ts"), "clase": _clase({"nombre": e.get("interfaz")})}
                for e in red.get("eventos") or [] if e.get("tipo") == "perdida" and e.get("interfaz")]
    from ..red_lectura import continuidad as rc
    try:
        cont = (rc.resumen() or {}).get("motor") or {}
    except Exception:  # noqa: BLE001
        cont = {}
    try:
        nv = rc.nodos()
    except Exception:  # noqa: BLE001
        nv = {"motor_responde": False}
    nodos = [{"id": n.get("id"), "disponibilidad": (n.get("availability") or {}).get("display") or n.get("state"),
              "desde": (n.get("availability") or {}).get("since")} for n in nv.get("nodes") or []]
    usada = cont.get("usada_ultima") or {}
    return {"ts": round(time.time(), 1), "network_engine": red.get("network_engine"), "internet": red.get("internet"),
            "origen": red.get("origen_datos"), "enlaces": enlaces, "perdidas": perdidas[:30],
            "continuidad": {"seleccionada": (cont.get("seleccionada") or {}).get("kind"), "usada": usada.get("kind"),
                            "conmutaciones": cont.get("conmutaciones")},
            "publicador_al_dia": bool(nv.get("motor_responde")) and nv.get("publisher") == "activo" and not nv.get("stale"),
            "nodos": nodos}


# ------------------------------------------------------------------------------------------------ veredictos
def _v(estado: str, *motivos: str) -> dict:
    return {"estado": estado, "motivos": list(motivos)}


def _fecha(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d-%m %H:%M:%S")


def _iso_a_ts(s: str | None) -> float | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _real(lecturas: list[dict]) -> list[dict]:
    """Solo cuentan lecturas de Network Engine con mediciones REALES (una red simulada no prueba nada físico)."""
    return [x for x in lecturas if x.get("network_engine") == "disponible" and x.get("origen") != "SIMULADO"]


def evaluar(pid: str, r: dict) -> dict:
    lect, evs = r.get("lecturas") or [], r.get("evidencias") or []
    if not lect and not evs:
        return _v("SIN_EVIDENCIA", "Aún no hay ninguna lectura ni evidencia guardada.")
    simuladas = [x for x in lect if x.get("origen") == "SIMULADO"]
    lr = _real(lect)
    if pid in "ABC" and simuladas and not lr:
        return _v("NO_CONCLUYENTE", "Las lecturas son de una red SIMULADA: no demuestran nada del equipo real.")
    if pid == "A":
        if len(lr) < 2 or lr[-1]["ts"] - lr[0]["ts"] < A_SEPARACION_S:
            return _v("EN_CURSO", f"Hacen falta 2 lecturas reales separadas al menos {A_SEPARACION_S // 60} min "
                      f"(hay {len(lr)}).")
        malas = [x for x in lr if not (x["enlaces"].get("ethernet") == "disponible" and x.get("internet") == "DISPONIBLE"
                                       and x["enlaces"].get("wifi") != "disponible" and x["enlaces"].get("telefono") != "disponible")]
        if malas:
            return _v("FALLA", f"La lectura de las {_fecha(malas[0]['ts'])} no muestra solo Ethernet con internet: "
                      f"{malas[0]['enlaces']}, internet {malas[0].get('internet')}.")
        t0, t1 = lr[0]["ts"], lr[-1]["ts"]
        cortes = {p["ts"] for x in lr for p in x.get("perdidas") or []
                  if p.get("clase") == "ethernet" and t0 <= (_iso_a_ts(p["ts"]) or 0) <= t1}
        if cortes:
            return _v("FALLA", f"Network Engine registró {len(cortes)} pérdida(s) de Ethernet durante la prueba.")
        return _v("PASA", f"{len(lr)} lecturas en {round((t1 - t0) / 60, 1)} min: solo Ethernet, con internet, sin cortes.")
    if pid == "B":
        if not lr:
            return _v("EN_CURSO", "Falta una lectura real.")
        ok = [x for x in lr if x["enlaces"].get("wifi") == "disponible" and x["enlaces"].get("telefono") == "disponible"
              and x["enlaces"].get("ethernet") != "disponible" and x.get("internet") == "DISPONIBLE"]
        if ok:
            return _v("PASA", f"Lectura de las {_fecha(ok[-1]['ts'])}: Wi‑Fi y teléfono disponibles, cable sin servicio.")
        u = lr[-1]
        return _v("FALLA", f"Ninguna lectura muestra Wi‑Fi y teléfono a la vez sin cable (última: {u['enlaces']}).")
    if pid == "C":
        por = {}
        for x in lr:
            if x.get("momento"):
                por.setdefault(x["momento"], []).append(x)
        falta = [m for m in PRUEBAS["C"]["momentos"] if m not in por]
        if falta:
            return _v("EN_CURSO", "Faltan las lecturas: " + ", ".join(falta) + ".")
        a, d, z = por["antes"][-1], por["durante"][-1], por["despues"][-1]
        if not (a["ts"] < d["ts"] < z["ts"]):
            return _v("NO_CONCLUYENTE", "Las lecturas antes/durante/después no están en orden.")
        mot = []
        if a["enlaces"].get("wifi") != "disponible":
            mot.append("antes: el Wi‑Fi no estaba disponible")
        if d["enlaces"].get("wifi") == "disponible":
            mot.append("durante: el Wi‑Fi seguía disponible (no hubo corte)")
        if d["enlaces"].get("telefono") != "disponible" or d.get("internet") != "DISPONIBLE":
            mot.append("durante: sin teléfono disponible o sin internet")
        if z["enlaces"].get("wifi") != "disponible" or z.get("internet") != "DISPONIBLE":
            mot.append("después: el Wi‑Fi no volvió o no hay internet")
        if mot:
            return _v("FALLA", *mot)
        extra = "" if d["continuidad"].get("usada") in (None, "") else f" Conexión usada durante el corte: {d['continuidad']['usada']}."
        return _v("PASA", "Wi‑Fi → teléfono → Wi‑Fi, con internet en todo momento." + extra)
    if pid == "D":
        if not evs:
            return _v("SIN_EVIDENCIA", "Falta el informe de la sesión del servidor de validación.")
        e = evs[-1]
        if str(e.get("texto", "")).strip().upper().startswith("BLOQUEADO"):
            return _v("BLOQUEADO", "Registrado como bloqueado: " + str(e["texto"])[:200])
        rep = next((x.get("json") for x in reversed(evs) if isinstance(x.get("json"), dict) and "page_reloads" in x["json"]), None)
        if rep is None:
            return _v("NO_CONCLUYENTE", "La evidencia no es un informe /session-report (faltan beats y page_reloads).")
        mot = []
        if not rep.get("beats"):
            mot.append("el servidor no recibió latidos")
        if rep.get("page_reloads"):
            mot.append(f"la página se recargó {rep['page_reloads']} vez/veces: la sesión se perdió")
        st = next((x.get("json") for x in reversed(evs) if isinstance(x.get("json"), dict) and "writes" in x["json"]), None)
        if st is not None:
            dup = {k: v for k, v in (st.get("writes") or {}).items() if v != 1}
            if dup:
                mot.append(f"{len(dup)} clave(s) de escritura con recuento distinto de 1")
        if mot:
            return _v("FALLA", *mot)
        return _v("PASA", f"{rep['beats']} latidos, 0 recargas, hueco máximo {rep.get('max_gap_s')} s"
                  + ("; escrituras sin duplicados." if st is not None else "; sin /stats (escrituras no comprobadas)."))
    if pid in ("E", "F"):
        if len(lect) < 2:
            return _v("EN_CURSO", "Registro en marcha o sin empezar (hacen falta varias lecturas).")
        if not all(x.get("publicador_al_dia") for x in lect):
            return _v("NO_CONCLUYENTE", "En alguna lectura los nodos no se estaban actualizando (publicador detenido o "
                      "información antigua): el registro no sirve como evidencia.")
        seq = [((x.get("nodos") or [{}])[0].get("disponibilidad"), x["ts"]) for x in lect]
        estados = [s for s, _ in seq]
        if pid == "E":
            if "desconectado" not in estados:
                return _v("EN_CURSO", "Todavía no se ha visto «Desconectado» (tras 3 fallos seguidos, unos 50 s).")
            i = estados.index("desconectado")
            if not any(s in ("recuperado", "disponible") for s in estados[i:]):
                return _v("EN_CURSO", "Se vio «Desconectado» a las " + _fecha(seq[i][1]) + "; falta la recuperación.")
            j = next(k for k in range(i, len(estados)) if estados[k] in ("recuperado", "disponible"))
            return _v("PASA", f"Desconectado a las {_fecha(seq[i][1])} y de vuelta a las {_fecha(seq[j][1])}.")
        if "desconectado" in estados:
            return _v("FALLA", "La interrupción breve llegó a marcar «Desconectado».")
        puntual = [t for s, t in seq if s in ("degradado", "sin_confirmar")]
        if not puntual:
            return _v("EN_CURSO", "Todavía no se ha visto el fallo puntual.")
        if estados[-1] not in ("disponible", "recuperado"):
            return _v("EN_CURSO", "Se vio el fallo puntual; falta que vuelva a «Disponible».")
        return _v("PASA", f"Fallo puntual a las {_fecha(puntual[0])}, sin «Desconectado», y vuelta a «Disponible».")
    if pid == "G":
        hora = next((x.get("hora_ts") for x in reversed(evs) if x.get("hora_ts")), None)
        if hora is None:
            return _v("SIN_EVIDENCIA", "Falta la hora del inicio de sesión de Ronaldo.")
        post = [x for x in lect if x["ts"] >= hora]
        if not post:
            return _v("EN_CURSO", "Falta una lectura posterior al inicio de sesión.")
        x = post[-1]
        n = (x.get("nodos") or [{}])[0]
        if not x.get("publicador_al_dia"):
            return _v("NO_CONCLUYENTE", "Los nodos no se estaban actualizando en la lectura.")
        if n.get("disponibilidad") not in ("disponible", "recuperado"):
            return _v("FALLA", f"Tras el inicio de sesión el nodo está «{n.get('disponibilidad')}».")
        desde = n.get("desde")
        if desde is None or desde < hora - G_TOLERANCIA_S:
            return _v("NO_CONCLUYENTE", "El nodo ya estaba disponible antes de esa hora: no demuestra el arranque con "
                      "el inicio de sesión (¿la hora es correcta?).")
        return _v("PASA", f"Disponible desde las {_fecha(desde)}, tras el inicio de sesión de las {_fecha(hora)}.")
    return _v("SIN_EVIDENCIA")


def _vista(d: dict) -> list[dict]:
    out = []
    for pid, p in PRUEBAS.items():
        r = d.get(pid) or {"lecturas": [], "evidencias": [], "intentos": []}
        out.append({"id": pid, **p, "veredicto": evaluar(pid, r), "lecturas": r["lecturas"][-40:],
                    "n_lecturas": len(r["lecturas"]), "evidencias": r["evidencias"][-5:], "intentos": len(r.get("intentos") or [])})
    return out


def _solo_lab():
    if not entorno.lab_enabled():
        raise HTTPException(404, "Solo laboratorio")


def _prueba(pid: str) -> str:
    pid = pid.upper()
    if pid not in PRUEBAS:
        raise HTTPException(404, "Prueba desconocida")
    return pid


@router.get("")
def listar(user: CurrentUser = Depends(require_admin)):
    _solo_lab()
    with _lock:
        return {"pruebas": _vista(_cargar()), "nota": "El veredicto lo calcula el programa con las evidencias guardadas; "
                "no se puede aprobar a mano."}


class LecturaIn(BaseModel):
    momento: str | None = Field(default=None, max_length=20)


@router.post("/{pid}/lectura")
def lectura(pid: str, body: LecturaIn, request: Request, user: CurrentUser = Depends(require_admin)):
    _solo_lab()
    pid = _prueba(pid)
    if body.momento and body.momento not in (PRUEBAS[pid].get("momentos") or []):
        raise HTTPException(400, "Momento no válido para esta prueba")
    x = tomar_lectura(request)
    if body.momento:
        x["momento"] = body.momento
    with _lock:
        d = _cargar()
        r = _registro(d, pid)
        r["lecturas"].append(x)
        del r["lecturas"][:-MAX_LECTURAS]
        _guardar(d)
        return {"lectura": x, "veredicto": evaluar(pid, r)}


class EvidenciaIn(BaseModel):
    texto: str = Field(min_length=1, max_length=MAX_EVIDENCIA)


@router.post("/{pid}/evidencia")
def evidencia(pid: str, body: EvidenciaIn, request: Request, user: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    _solo_lab()
    pid = _prueba(pid)
    if "evidencia" not in PRUEBAS[pid]["modo"]:
        raise HTTPException(400, "Esta prueba se demuestra con lecturas, no con texto")
    texto = body.texto.strip()
    e: dict[str, Any] = {"ts": round(time.time(), 1), "por": user.username, "texto": texto[:MAX_EVIDENCIA]}
    try:
        j = json.loads(texto)
        if isinstance(j, dict):
            e["json"] = j
    except ValueError:
        pass
    if pid == "G":
        try:
            e["hora_ts"] = datetime.strptime(texto[:16], "%Y-%m-%d %H:%M").timestamp()
        except ValueError:
            raise HTTPException(400, "Escriba la hora como AAAA-MM-DD HH:MM (hora de esta MSI)") from None
    with _lock:
        d = _cargar()
        r = _registro(d, pid)
        r["evidencias"].append(e)
        del r["evidencias"][:-20]
        _guardar(d)
        v = evaluar(pid, r)
    with db.session() as s:
        security.audit(s, user.username, "validacion_fisica_evidencia", pid, {"veredicto": v["estado"]}, client_ip(request))
    return {"veredicto": v}


@router.post("/{pid}/nuevo-intento")
def nuevo_intento(pid: str, request: Request, user: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """Aparta (no borra) las lecturas y evidencias del intento actual y empieza de cero."""
    _solo_lab()
    pid = _prueba(pid)
    with _lock:
        d = _cargar()
        r = _registro(d, pid)
        r["intentos"].append({"cerrado": round(time.time(), 1), "veredicto": evaluar(pid, r),
                              "lecturas": r["lecturas"][-60:], "evidencias": r["evidencias"]})
        del r["intentos"][:-10]
        r["lecturas"], r["evidencias"] = [], []
        _guardar(d)
    with db.session() as s:
        security.audit(s, user.username, "validacion_fisica_nuevo_intento", pid, {}, client_ip(request))
    return {"ok": True}
