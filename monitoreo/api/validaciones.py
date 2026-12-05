"""E25 · Asistente de validaciones físicas A–G (solo laboratorio, administradores).

Reúne en una pantalla las siete comprobaciones físicas pendientes: qué hacer, quién lo hace y qué cuenta como «pasa».
Reutiliza lo que Monitor ya lee de Network Engine (interfaces, continuidad y nodos remotos, siempre en SOLO LECTURA): cada
«lectura» guarda una foto de ese estado con su hora (procedencia DIRECTA). Lo que viene de otro equipo (informe del
servidor de validación, hora de inicio de sesión de Ronaldo, momento del cierre del agente) lo aporta una persona
(procedencia MANUAL) y así consta en el veredicto.

Reglas (cierre E25):
- El veredicto lo calcula el programa con criterios fijos a partir de lo guardado; no hay forma de aprobar a mano.
- Solo cuentan mediciones REALES y RECIENTES: origen «MEDIDO» explícito (un origen desconocido NO es real), Network Engine
  disponible, su estado leído hace poco y cada enlace medido hace poco.
- La ausencia de eventos en un historial incompleto no demuestra nada: las pruebas de duración (A, E, F) exigen un
  registro continuo, sin huecos, que cubra todo el intervalo.
- E, F y G se evalúan sobre el nodo ELEGIDO por la persona, nunca el primero de la lista.
- Cada intento se conserva completo; el almacenamiento se escribe de forma atómica, con copia anterior, y un archivo
  dañado nunca se sobrescribe con un estado vacío.
No ejecuta nada en la red, en Windows ni en los nodos: solo lee y anota. Sin credenciales ni datos de expedientes.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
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

log = logging.getLogger("monitoreo.validaciones")
router = APIRouter(prefix="/api/validaciones-fisicas")
_lock = threading.Lock()

MAX_LECTURAS = 1000           # por intento; al llegar al tope se pide un intento nuevo (nunca se descartan lecturas)
MAX_EVIDENCIAS = 50
MAX_EVIDENCIA = 20000
NE_MAX_ANTIGUEDAD_S = 30      # el estado de Network Engine que ve Monitor no puede tener más de esto
ENLACE_MAX_MEDIDA_S = 120     # cada enlace medido hace como mucho esto (sondeo de enlaces caídos ≈ 60 s)
CONTINUIDAD_MAX_S = 90        # la última consulta segura por la conexión usada, hace como mucho esto
HUECO_MAX_S = 20              # registro continuo: entre dos lecturas válidas no puede haber más de esto
REGISTRO_PASO_S = 5
A_DURACION_S = 300
F_VENTANA = (-10, 120)        # el fallo puntual debe verse entre 10 s antes y 120 s después del cierre marcado
G_ANTES_S, G_DESPUES_S = 120, 600   # arranque del agente entre 2 min antes y 10 min después del inicio de sesión
D_MAX_ULTIMO_LATIDO_S = 900
D_MIN_DURACION_S = 60
CLASE_CONTINUIDAD = {"wifi": "wifi", "tether": "telefono", "mobile": "telefono", "ethernet": "ethernet"}

PRUEBAS: dict[str, dict] = {
    "A": {"titulo": "MSI solo con Ethernet", "quien": "Diego, delante de la MSI",
          "pasos": ["Conecte el cable de red. Apague el Wi‑Fi desde la bandeja y desconecte el teléfono.",
                    "Pulse «Registrar» y deje esta pantalla VISIBLE (en primer plano) al menos 5 minutos sin tocar nada."],
          "criterio": "Registro continuo de al menos 5 min (lecturas reales y recientes cada 5 s, sin huecos de más de "
                      f"{HUECO_MAX_S} s) en el que TODAS las lecturas muestran Ethernet disponible, Wi‑Fi y teléfono sin "
                      "servicio e internet disponible, y Network Engine no registra ninguna pérdida de Ethernet.",
          "modo": "registro", "registro_s": 360},
    "B": {"titulo": "MSI con Wi‑Fi y teléfono por USB", "quien": "Diego, delante de la MSI",
          "pasos": ["Desconecte el cable de red. Wi‑Fi encendido y teléfono por USB con el anclaje activo.",
                    "En Network Engine («Conexiones → Continuidad») active las consultas seguras con Wi‑Fi como principal y "
                    "con el servicio de salud PROPIO externo como objetivo (https://…/v1/salud; no 127.0.0.1: desde ahí no se "
                    "ve la salida). La credencial va aparte, nunca en la dirección.",
                    "Cuando «Red» muestre los dos enlaces, pulse «Tomar lectura»."],
          "criterio": "Una lectura real y reciente con Wi‑Fi y teléfono disponibles, Ethernet sin enlace y sin servicio, "
                      "internet disponible y la última consulta segura hecha EFECTIVAMENTE por la conexión principal "
                      "(Wi‑Fi o teléfono, nunca Ethernet) y respondida por el servicio de salud propio externo (salida pública "
                      "vista). Que un adaptador esté disponible no prueba que se use. No exige IP públicas distintas.",
          "modo": "lecturas"},
    "C": {"titulo": "Conmutación y vuelta al enlace principal", "quien": "Diego, delante de la MSI",
          "pasos": ["Con la situación de B (consultas seguras activas): lectura «antes».",
                    "Apague el Wi‑Fi. Cuando «Red» lo muestre caído, lectura «durante».",
                    "Encienda el Wi‑Fi. Cuando vuelva, lectura «después»."],
          "criterio": "En orden y con lecturas reales y recientes: antes, consultas por Wi‑Fi; durante, Wi‑Fi sin servicio y "
                      "consultas EFECTIVAMENTE por el teléfono (con una conmutación registrada); después, Wi‑Fi de nuevo y "
                      "consultas otra vez por Wi‑Fi. Ethernet sin enlace en las tres, internet disponible y las tres consultas "
                      "respondidas por el servicio de salud propio externo. La continuidad NO exige IP públicas distintas: la "
                      "independencia de proveedor se informa APARTE (salidas distintas / misma salida / sin evidencia).",
          "modo": "momentos", "momentos": ["antes", "durante", "despues"]},
    "D": {"titulo": "Continuidad del túnel hasta el servidor propio", "quien": "Diego + Ronaldo (servidor de validación)",
          "pasos": ["Pulse «Generar sesión»: aparece un identificador de sesión (sid) solo para este intento.",
                    "Ronaldo abre el servidor de validación (encargo §5), que solo admite a la MSI.",
                    "En la MSI abra la página /session?sid=<ese sid> del servidor y repita la conmutación de C (con sus "
                    "lecturas «antes», «durante» y «después»).",
                    "Pegue aquí el informe GET /session-report?sid=<sid> y, en otra evidencia, GET /stats.",
                    "Si el cortafuegos de Windows bloqueó el servidor, escriba BLOQUEADO y el motivo."],
          "criterio": "Informe con la estructura completa del servidor, del sid de este intento, latidos recibidos y 0 "
                      "recargas; la sesión empezó después de generar el sid y cubre la lectura «durante» de C; /stats "
                      "aportado y cada clave de escritura cuenta exactamente 1. Sin /stats NO se da por comprobada la "
                      "ausencia de duplicados. Esta evidencia la aporta una persona (procedencia manual) y así consta.",
          "modo": "evidencia"},
    "E": {"titulo": "Desconexión larga y recuperación del agente remoto", "quien": "Ronaldo, por llamada (encargo §4)",
          "pasos": ["Elija el nodo de Ronaldo en la lista.",
                    "Pulse «Registrar 15 min» ANTES de que Ronaldo cierre el agente y deje esta pantalla visible.",
                    "Ronaldo cierra el agente y lo vuelve a abrir a los 3 minutos.",
                    "Deje el registro en marcha hasta que el nodo vuelva a «Disponible»."],
          "criterio": "Con el publicador al día y el registro sin huecos: el nodo ELEGIDO pasa por degradación (fallos sin "
                      "confirmar), después «Desconectado» y después una recuperación CONFIRMADA («Recuperado» o "
                      "«Disponible» con hora de recuperación), y termina disponible.",
          "modo": "registro", "registro_s": 900, "nodo": True},
    "F": {"titulo": "Interrupción breve observada", "quien": "Ronaldo, por llamada (encargo §4, paso 3)",
          "pasos": ["Elija el nodo de Ronaldo en la lista.",
                    "Pulse «Registrar 15 min» y deje esta pantalla visible.",
                    "En el mismo momento en que Ronaldo cierre el agente, pulse «Ronaldo cierra ahora».",
                    "Ronaldo abre el agente a los 5 segundos. Deje el registro en marcha 2 minutos más como mínimo."],
          "criterio": "Con el publicador al día y el registro sin huecos: entre 10 s antes y 2 min después del cierre "
                      "marcado, alguna comprobación del nodo ELEGIDO observa el fallo; nunca llega a «Desconectado» y "
                      "termina disponible. Si ninguna sonda observa el corte, el resultado es NO CONCLUYENTE.",
          "modo": "registro", "registro_s": 900, "nodo": True},
    "G": {"titulo": "Arranque automático en el próximo inicio de sesión de Ronaldo", "quien": "Ronaldo, cuando le toque",
          "pasos": ["Elija el nodo de Ronaldo en la lista.",
                    "Ronaldo inicia sesión en su PC con normalidad, sin abrir nada a mano, y dice la hora exacta.",
                    "Escriba aquí esa hora (AAAA-MM-DD HH:MM, hora de la MSI) y pulse «Tomar lectura»."],
          "criterio": "Lectura posterior a esa hora, con el publicador al día y el nodo elegido disponible, en la que el "
                      f"PROCESO del agente arrancó entre {G_ANTES_S // 60} min antes y {G_DESPUES_S // 60} min después del "
                      "inicio de sesión (hora de arranque que calcula Network Engine con el tiempo que el agente lleva "
                      "vivo; no basta con la hora desde la que el nodo cuenta como disponible).",
          "modo": "evidencia+lectura", "nodo": True},
}


# ------------------------------------------------------------------------------------------------ almacenamiento
class AlmacenDanado(RuntimeError):
    pass


def _dir() -> Path:
    return Path(settings.data_dir) / "validaciones_fisicas"


def _archivo() -> Path:
    return _dir() / "estado.json"


def _leer_json(p: Path) -> dict | None:
    """None si no existe; AlmacenDanado si existe pero no es un objeto JSON válido."""
    try:
        raw = p.read_text("utf-8")
    except FileNotFoundError:
        return None
    try:
        d = json.loads(raw)
    except ValueError as e:
        raise AlmacenDanado(str(p)) from e
    if not isinstance(d, dict):
        raise AlmacenDanado(str(p))
    return d


def _cargar() -> dict:
    """Estado actual. Si el archivo principal está dañado se usa la copia anterior (y el dañado se aparta, no se borra);
    si también lo está, se detiene todo: nunca se empieza «de cero» encima de evidencias que no se pudieron leer."""
    p, bak = _archivo(), _archivo().with_suffix(".bak")
    try:
        d = _leer_json(p)
        return d if d is not None else (_leer_json(bak) or {})
    except AlmacenDanado:
        try:
            d = _leer_json(bak)
        except AlmacenDanado:
            d = None
        if d is None:
            raise AlmacenDanado("El registro de validaciones está dañado y no hay copia legible: no se escribe nada "
                                f"encima. Revise {p}.") from None
        apartado = p.with_name(f"estado.danado-{int(time.time())}.json")
        try:
            os.replace(p, apartado)
        except OSError:
            pass
        log.warning("validaciones: estado.json dañado; se usa la copia anterior (el dañado queda en %s)", apartado.name)
        return d


def _escribir_atomico(p: Path, doc: Any) -> None:
    """Archivo temporal propio, volcado a disco, y reemplazo con reintentos si Windows niega un momento el destino."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(doc, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        for i in range(10):
            try:
                os.replace(tmp, p)
                return
            except PermissionError:
                if i == 9:
                    raise
                time.sleep(0.1)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _guardar(d: dict) -> None:
    p = _archivo()
    if p.exists():
        shutil.copy2(p, p.with_suffix(".bak"))   # la copia anterior: si el reemplazo fallara a medias, queda la buena
    _escribir_atomico(p, d)


def _registro(d: dict, pid: str) -> dict:
    r = d.setdefault(pid, {})
    for k, v in (("lecturas", []), ("evidencias", []), ("intentos", []), ("nodo", None), ("sid", None), ("marcas", [])):
        r.setdefault(k, v)
    return r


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


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _nodo_lectura(n: dict) -> dict:
    a = n.get("availability") or {}
    lf = a.get("last_failure") or {}
    return {"id": n.get("id"), "nombre": n.get("name"), "disponibilidad": a.get("display") or n.get("state"),
            "estado": a.get("state"), "info_antigua": bool(n.get("info_antigua")),
            "fallos_seguidos": int(_num(a.get("consecutive_failures")) or 0), "desde": _num(a.get("since")),
            "caido_desde": _num(a.get("down_since")), "recuperado_en": _num(a.get("recovered_at")),
            "ultimo_fallo": _num(lf.get("at")) if isinstance(lf, dict) else None,
            "agente_arranco": _num(n.get("agent_started_at")), "comprobado": _num(n.get("checked_at"))}


def tomar_lectura(request: Request) -> dict:
    """Foto de lo que Monitor ya lee de Network Engine. Sin IP ni credenciales."""
    svc = getattr(request.app.state, "red", None)
    red = svc.estado() if svc is not None else {"network_engine": getattr(request.app.state, "red_razon", None)}
    enlaces: dict[str, dict] = {}
    for i in red.get("interfaces") or []:
        c = _clase(i)
        if not c:
            continue
        e = {"estado": "disponible" if i.get("disponible") else "sin_servicio", "enlace": i.get("enlace"),
             "medida_hace_s": _num(i.get("medida_hace_s"))}
        # varias interfaces de la misma clase: cuenta la disponible (si la hay)
        if c not in enlaces or (e["estado"] == "disponible" and enlaces[c]["estado"] != "disponible"):
            enlaces[c] = e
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
    usada = cont.get("usada_ultima") or {}
    return {"ts": round(time.time(), 1), "procedencia": "directa", "network_engine": red.get("network_engine"),
            "internet": red.get("internet"), "origen": red.get("origen_datos"),
            "ne_antiguedad_s": _num(red.get("antiguedad_s")), "enlaces": enlaces, "perdidas": perdidas[:30],
            "continuidad": {"activa": bool(cont.get("activa")), "seleccionada": (cont.get("seleccionada") or {}).get("kind"),
                            "usada": usada.get("kind"), "usada_hace_s": _num(usada.get("age_s")),
                            "conmutaciones": cont.get("conmutaciones"),
                            # E27: lo que vio el servidor propio (pública/privada/no_informada) y si las conexiones
                            # usadas salen con IP públicas distintas (Network Engine E27; antes: None)
                            "salida": usada.get("salida_observada"),
                            "salidas_publicas": (cont.get("salidas_publicas") or {}).get("veredicto"),
                            # E27.1: disponibilidad / continuidad / independencia por separado (NE E27.1; antes: None)
                            "evidencias": cont.get("evidencias") if isinstance(cont.get("evidencias"), dict) else None},
            "publicador_al_dia": bool(nv.get("motor_responde")) and nv.get("publisher") == "activo" and not nv.get("stale"),
            "nodos": [_nodo_lectura(n) for n in nv.get("nodes") or []]}


# ------------------------------------------------------------------------------------------------ veredictos
def _v(estado: str, *motivos: str, procedencia: str = "directa") -> dict:
    return {"estado": estado, "motivos": [m for m in motivos if m], "procedencia": procedencia}


def _fecha(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d-%m %H:%M:%S")


def _iso_a_ts(s: Any) -> float | None:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _enl(x: dict, c: str) -> dict:
    e = (x.get("enlaces") or {}).get(c)
    return e if isinstance(e, dict) else {}


def no_real(x: dict, clases: tuple = ()) -> str | None:
    """Motivo por el que una lectura NO es una medición real y reciente (None = sí lo es)."""
    if x.get("procedencia") != "directa":
        return "no la tomó Monitor"
    if x.get("origen") != "MEDIDO":
        return f"origen de los datos «{x.get('origen') or 'desconocido'}» (solo cuenta «MEDIDO»)"
    if x.get("network_engine") != "disponible":
        return "Network Engine no respondía"
    ant = _num(x.get("ne_antiguedad_s"))
    if ant is None or ant > NE_MAX_ANTIGUEDAD_S:
        return f"estado de Network Engine antiguo ({ant if ant is not None else '¿?'} s)"
    for c in clases:
        m = _num(_enl(x, c).get("medida_hace_s"))
        if m is None or m > ENLACE_MAX_MEDIDA_S:
            return f"enlace {c} sin medición reciente ({m if m is not None else 'sin dato'} s)"
    return None


def _usa(x: dict) -> str | None:
    """Clase de la conexión por la que salió EFECTIVAMENTE la última consulta segura (None si no consta o es antigua)."""
    c = x.get("continuidad") or {}
    hace = _num(c.get("usada_hace_s"))
    if not c.get("activa") or hace is None or hace > CONTINUIDAD_MAX_S:
        return None
    return CLASE_CONTINUIDAD.get(str(c.get("usada") or ""))


SALIDA_TXT = {"privada": "el servidor de las consultas está en esta máquina o en la red local (127.0.0.1): no demuestra "
                         "la salida a internet por esa conexión",
              "no_informada": "el servidor de las consultas no informa la IP que ve",
              None: "Network Engine no informa qué IP vio el servidor (versión anterior a E27)"}


def _salida(x: dict) -> str | None:
    """E27: motivo por el que la última consulta NO demuestra la salida pública (None = sí la demuestra)."""
    s = (x.get("continuidad") or {}).get("salida")
    if s == "publica":
        return None
    return "salida pública sin demostrar: " + SALIDA_TXT.get(s, str(s)) + ". Use el servicio de salud propio fuera de la " \
           "MSI (docs E27)"


def _ethernet_fuera(x: dict) -> bool:
    e = _enl(x, "ethernet")
    return e.get("estado") != "disponible" and _norm(e.get("enlace")) != "activo"


def _huecos(lect: list[dict]) -> float:
    return max((b["ts"] - a["ts"] for a, b in zip(lect, lect[1:])), default=0.0)


def _nodo_de(x: dict, nid: str) -> dict | None:
    return next((n for n in x.get("nodos") or [] if n.get("id") == nid), None)


def _registro_nodo(lect: list[dict], nid: str) -> tuple[list[tuple[dict, dict]], str | None]:
    """Lecturas del nodo elegido; motivo si el registro no sirve como evidencia (publicador, información antigua, huecos)."""
    filas = []
    for x in lect:
        n = _nodo_de(x, nid)
        if x.get("procedencia") != "directa":
            return [], "hay lecturas que no tomó Monitor"
        if not x.get("publicador_al_dia"):
            return [], (f"a las {_fecha(x['ts'])} los nodos no se estaban actualizando (publicador detenido o información "
                        "antigua): el registro no sirve como evidencia")
        if n is None:
            return [], f"a las {_fecha(x['ts'])} el nodo elegido no aparecía en Network Engine"
        if n.get("info_antigua"):
            return [], f"a las {_fecha(x['ts'])} la información del nodo elegido era antigua"
        filas.append((x, n))
    h = _huecos([x for x, _ in filas])
    if h > HUECO_MAX_S:
        return [], (f"el registro tiene un hueco de {round(h)} s (máximo {HUECO_MAX_S} s): ¿se ocultó la pantalla o se "
                    "paró el registro? Sin cobertura continua no se puede afirmar lo que pasó en el hueco")
    return filas, None


def _fallo_obs(n: dict) -> bool:
    return n.get("estado") in ("degradado", "recuperando") or (n.get("fallos_seguidos") or 0) >= 1


def _ev_a(lect: list[dict]) -> dict:
    if not lect:
        return _v("SIN_EVIDENCIA", "Aún no hay ninguna lectura.")
    malas = [(x, no_real(x, ("ethernet",))) for x in lect]
    malas = [(x, m) for x, m in malas if m]
    if malas:
        x, m = malas[0]
        return _v("NO_CONCLUYENTE", f"La lectura de las {_fecha(x['ts'])} no es una medición real y reciente: {m}.")
    h = _huecos(lect)
    if h > HUECO_MAX_S:
        return _v("NO_CONCLUYENTE", f"El registro tiene un hueco de {round(h)} s (máximo {HUECO_MAX_S} s): sin cobertura "
                  "continua, que no haya eventos no demuestra que no hubo cortes. Empiece un intento nuevo con la pantalla "
                  "visible.")
    t0, t1 = lect[0]["ts"], lect[-1]["ts"]
    for x in lect:
        e = x.get("enlaces") or {}
        if not (_enl(x, "ethernet").get("estado") == "disponible" and x.get("internet") == "DISPONIBLE"
                and _enl(x, "wifi").get("estado") != "disponible" and _enl(x, "telefono").get("estado") != "disponible"):
            return _v("FALLA", f"La lectura de las {_fecha(x['ts'])} no muestra solo Ethernet con internet: "
                      + ", ".join(f"{k} {v.get('estado')}" for k, v in e.items()) + f"; internet {x.get('internet')}.")
    cortes = {p["ts"] for x in lect for p in x.get("perdidas") or []
              if p.get("clase") == "ethernet" and t0 - 5 <= (_iso_a_ts(p["ts"]) or 0) <= t1}
    if cortes:
        return _v("FALLA", f"Network Engine registró {len(cortes)} pérdida(s) de Ethernet durante el registro.")
    if t1 - t0 < A_DURACION_S:
        return _v("EN_CURSO", f"Registro continuo de {round((t1 - t0) / 60, 1)} min; hacen falta {A_DURACION_S // 60} min.")
    return _v("PASA", f"{len(lect)} lecturas reales en {round((t1 - t0) / 60, 1)} min, sin huecos de más de {HUECO_MAX_S} s: "
              "solo Ethernet, con internet, en todas; ninguna pérdida de Ethernet.")


def _ev_b(lect: list[dict]) -> dict:
    if not lect:
        return _v("SIN_EVIDENCIA", "Aún no hay ninguna lectura.")
    reales = [x for x in lect if not no_real(x, ("wifi", "telefono", "ethernet"))]
    if not reales:
        return _v("NO_CONCLUYENTE", "Ninguna lectura es una medición real y reciente: "
                  + str(no_real(lect[-1], ("wifi", "telefono", "ethernet"))) + ".")
    mot = []
    for x in reversed(reales):
        mot = []
        if not (_enl(x, "wifi").get("estado") == "disponible" and _enl(x, "telefono").get("estado") == "disponible"):
            mot.append("Wi‑Fi y teléfono no estaban disponibles a la vez")
        if not _ethernet_fuera(x):
            mot.append("Ethernet tenía enlace o servicio (interviene)")
        if x.get("internet") != "DISPONIBLE":
            mot.append("sin internet")
        usa = _usa(x)
        if usa is None:
            mot.append("no consta ninguna consulta segura reciente: active las consultas seguras de Network Engine "
                       "(«Conexiones → Continuidad») para demostrar qué conexión se USA")
        elif usa not in ("wifi", "telefono"):
            mot.append(f"la última consulta salió por {usa}, no por Wi‑Fi ni por el teléfono")
        sal = _salida(x) if usa else None
        if sal:
            mot.append(sal)
        if not mot:
            return _v("PASA", f"Lectura de las {_fecha(x['ts'])}: Wi‑Fi y teléfono disponibles, Ethernet sin enlace, y las "
                      f"consultas salen efectivamente por {usa} (socket verificado por Network Engine) y llegan a internet "
                      "(servicio de salud propio externo). No exige IP públicas distintas.")
    x = reales[-1]
    duros = [m for m in mot if "consulta segura" not in m and "salida pública sin demostrar" not in m]
    return _v("FALLA" if duros else "NO_CONCLUYENTE",
              f"Última lectura real ({_fecha(x['ts'])}): " + "; ".join(mot) + ".")


def _ev_c(lect: list[dict]) -> dict:
    por: dict[str, list] = {}
    for x in lect:
        if x.get("momento"):
            por.setdefault(x["momento"], []).append(x)
    if not lect:
        return _v("SIN_EVIDENCIA", "Aún no hay ninguna lectura.")
    falta = [m for m in PRUEBAS["C"]["momentos"] if m not in por]
    if falta:
        return _v("EN_CURSO", "Faltan las lecturas: " + ", ".join(falta) + ".")
    a, d, z = por["antes"][-1], por["durante"][-1], por["despues"][-1]
    for nombre, x in (("antes", a), ("durante", d), ("después", z)):
        m = no_real(x, ("wifi", "telefono", "ethernet"))
        if m:
            return _v("NO_CONCLUYENTE", f"La lectura «{nombre}» no es una medición real y reciente: {m}.")
    if not (a["ts"] < d["ts"] < z["ts"]):
        return _v("NO_CONCLUYENTE", "Las lecturas antes/durante/después no están en orden.")
    mot = []
    for nombre, x in (("antes", a), ("durante", d), ("después", z)):
        if not _ethernet_fuera(x):
            mot.append(f"{nombre}: Ethernet tenía enlace o servicio (interviene)")
        if x.get("internet") != "DISPONIBLE":
            mot.append(f"{nombre}: sin internet")
    ua, ud, uz = _usa(a), _usa(d), _usa(z)
    if None in (ua, ud, uz):
        return _v("NO_CONCLUYENTE", "No consta qué conexión usaron EFECTIVAMENTE las consultas en "
                  + ", ".join(n for n, u in (("antes", ua), ("durante", ud), ("después", uz)) if u is None)
                  + ": active las consultas seguras de Network Engine. La disponibilidad de un adaptador no prueba su uso.",
                  *mot)
    if _enl(a, "wifi").get("estado") != "disponible" or ua != "wifi":
        mot.append(f"antes: Wi‑Fi {_enl(a, 'wifi').get('estado')}, consultas por {ua}")
    if _enl(d, "wifi").get("estado") == "disponible":
        mot.append("durante: el Wi‑Fi seguía disponible (no hubo corte)")
    if _enl(d, "telefono").get("estado") != "disponible" or ud != "telefono":
        mot.append(f"durante: teléfono {_enl(d, 'telefono').get('estado')}, consultas por {ud}")
    ca, cd = (a.get("continuidad") or {}).get("conmutaciones"), (d.get("continuidad") or {}).get("conmutaciones")
    if not (isinstance(ca, int) and isinstance(cd, int) and cd > ca):
        mot.append("durante: Network Engine no registró ninguna conmutación nueva")
    if _enl(z, "wifi").get("estado") != "disponible" or uz != "wifi":
        mot.append(f"después: Wi‑Fi {_enl(z, 'wifi').get('estado')}, consultas por {uz}")
    ind = _independencia(z)
    if mot:
        return {**_v("FALLA", *mot), "independencia": ind}
    # E27: sin servicio propio EXTERNO no se demuestra que las consultas llegaran a internet por cada conexión.
    # E27.1: NO se exige que las IP públicas sean distintas: eso es la independencia de proveedor, que va aparte.
    falta = [f"{n}: {m}" for n, x in (("antes", a), ("durante", d), ("después", z)) for m in [_salida(x)] if m]
    if falta:
        return {**_v("NO_CONCLUYENTE", "Conmutación y vuelta demostradas en el equipo (socket), pero no que las consultas "
                     "llegaran a internet por cada conexión.", *falta), "independencia": ind}
    return {**_v("PASA", "Continuidad efectiva: consultas autorizadas por Wi‑Fi → teléfono (conmutación registrada) → Wi‑Fi, "
                 "con internet y sin Ethernet en las tres lecturas, y respondidas por el servicio de salud propio externo.",
                 "Independencia de proveedor (aparte, no cuenta para C): " + ind["texto"]), "independencia": ind}


INDEPENDENCIA_TXT = {
    "distintas": ("SALIDAS_DISTINTAS", "el servicio propio vio IP públicas distintas por cada conexión: indicio de "
                  "proveedores distintos (el proveedor sigue siendo declarado)"),
    "alguna_igual": ("MISMA_SALIDA", "el servicio propio vio la MISMA IP pública por dos conexiones: comparten salida (p. ej. "
                     "el teléfono usa el mismo Wi‑Fi); la continuidad puede ser real, pero no hay independencia de proveedor"),
}


def _independencia(x: dict) -> dict:
    """E27.1 · Tercera pregunta, SEPARADA de la disponibilidad y de la continuidad."""
    sp = (x.get("continuidad") or {}).get("salidas_publicas")
    est, txt = INDEPENDENCIA_TXT.get(sp, ("SIN_EVIDENCIA", "sin evidencia de salidas públicas de dos conexiones"))
    return {"estado": est, "texto": txt}


_INFORME = {"sid": str, "beats": int, "gaps": list, "max_gap_s": (int, float), "page_reloads": int, "source_ips": list}


def _problemas_informe(j: dict) -> list[str]:
    p = [f"falta «{k}» o no es {t.__name__ if isinstance(t, type) else 'número'}"
         for k, t in _INFORME.items() if not isinstance(j.get(k), t) or isinstance(j.get(k), bool)]
    if "last_beat_age_s" not in j or not (j["last_beat_age_s"] is None or _num(j["last_beat_age_s"]) is not None):
        p.append("falta «last_beat_age_s»")
    if p:
        return p
    segs = j["source_ips"]
    if any(not isinstance(s, dict) or _num(s.get("from")) is None or _num(s.get("to")) is None
           or not isinstance(s.get("beats"), int) for s in segs):
        return ["tramos (source_ips) mal formados"]
    if sum(s["beats"] for s in segs) != j["beats"]:
        p.append("la suma de latidos por tramo no coincide con «beats»")
    if any(not isinstance(g, dict) or _num(g.get("seconds")) is None for g in j["gaps"]):
        p.append("huecos (gaps) mal formados")
    elif abs(max((g["seconds"] for g in j["gaps"]), default=0.0) - float(j["max_gap_s"])) > 0.11:
        p.append("«max_gap_s» no coincide con los huecos")
    if j["beats"] and (j.get("last_beat_age_s") is None or not segs):
        p.append("hay latidos pero no la hora del último")
    return p


def _ev_d(r: dict, todo: dict) -> dict:
    evs = r.get("evidencias") or []
    sid = (r.get("sid") or {})
    if not evs:
        return _v("SIN_EVIDENCIA", "Falta el informe de la sesión del servidor de validación."
                  + ("" if sid else " Empiece por «Generar sesión»."), procedencia="manual")
    e = evs[-1]
    if str(e.get("texto", "")).strip().upper().startswith("BLOQUEADO"):
        return _v("BLOQUEADO", "Registrado como bloqueado: " + str(e["texto"])[:200], procedencia="manual")
    if not sid:
        return _v("NO_CONCLUYENTE", "Este intento no tiene sid: pulse «Generar sesión» y use ese sid; un informe sin un sid "
                  "de este intento no se puede atribuir a esta prueba.", procedencia="manual")
    rep_e = next((x for x in reversed(evs) if isinstance(x.get("json"), dict) and "page_reloads" in x["json"]), None)
    if rep_e is None:
        return _v("NO_CONCLUYENTE", "Ninguna evidencia es un informe /session-report.", procedencia="manual")
    rep = rep_e["json"]
    prob = _problemas_informe(rep)
    if prob:
        return _v("NO_CONCLUYENTE", "El informe no tiene la estructura del servidor de validación: " + "; ".join(prob) + ".",
                  procedencia="manual")
    if rep["sid"] != sid.get("sid"):
        return _v("NO_CONCLUYENTE", f"El informe es de la sesión «{rep['sid'][:40]}», no del sid de este intento "
                  f"(«{sid.get('sid')}»).", procedencia="manual")
    if not rep["beats"]:
        return _v("FALLA", "El servidor no recibió ningún latido de la página.", procedencia="manual")
    # Correspondencia temporal sin comparar relojes de dos equipos: solo duraciones del servidor y horas de esta MSI.
    ultimo = float(rep["last_beat_age_s"])
    dur = max(s["to"] for s in rep["source_ips"]) - min(s["from"] for s in rep["source_ips"])
    fin_est = rep_e["ts"] - ultimo
    ini_est = fin_est - dur
    if ultimo > D_MAX_ULTIMO_LATIDO_S:
        return _v("NO_CONCLUYENTE", f"El último latido fue {round(ultimo)} s antes de pegar el informe (máximo "
                  f"{D_MAX_ULTIMO_LATIDO_S} s): no corresponde a esta sesión de prueba.", procedencia="manual")
    if dur < D_MIN_DURACION_S:
        return _v("NO_CONCLUYENTE", f"La sesión duró {round(dur)} s; hacen falta al menos {D_MIN_DURACION_S} s.",
                  procedencia="manual")
    if ini_est < sid["ts"] - 120:
        return _v("NO_CONCLUYENTE", "Según el informe la sesión empezó antes de generar el sid de este intento.",
                  procedencia="manual")
    durante = [x for x in (todo.get("C") or {}).get("lecturas") or []
               if x.get("momento") == "durante" and not no_real(x, ("wifi", "telefono")) and ini_est <= x["ts"] <= fin_est]
    if not durante:
        return _v("NO_CONCLUYENTE", f"La sesión (aprox. {_fecha(ini_est)}–{_fecha(fin_est)}) no cubre ninguna lectura real "
                  "«durante» de C: no consta que hubiera conmutación mientras la página latía.", procedencia="manual")
    if rep["page_reloads"]:
        return _v("FALLA", f"La página se recargó {rep['page_reloads']} vez/veces: la sesión se perdió.", procedencia="manual")
    st_e = next((x for x in reversed(evs) if isinstance(x.get("json"), dict) and "writes" in x["json"]), None)
    if st_e is None:
        return _v("NO_CONCLUYENTE", f"Sesión correcta ({rep['beats']} latidos, 0 recargas, hueco máximo "
                  f"{rep['max_gap_s']} s), pero falta /stats: sin estadísticas de escrituras no se comprueban duplicados.",
                  procedencia="manual")
    w = st_e["json"].get("writes")
    if not isinstance(w, dict) or not w or any(not isinstance(v, int) or isinstance(v, bool) for v in w.values()):
        return _v("NO_CONCLUYENTE", "/stats no trae escrituras válidas (vacío o mal formado): no se comprueban duplicados.",
                  procedencia="manual")
    if st_e["ts"] < ini_est:
        return _v("NO_CONCLUYENTE", "/stats se aportó antes de la sesión: no corresponde a esta prueba.", procedencia="manual")
    dup = {k: v for k, v in w.items() if v != 1}
    if dup:
        return _v("FALLA", f"{len(dup)} clave(s) de escritura con recuento distinto de 1 (duplicados o pérdidas).",
                  procedencia="manual")
    return _v("PASA", f"{rep['beats']} latidos, 0 recargas, hueco máximo {rep['max_gap_s']} s, sesión del sid de este "
              f"intento que cubre la lectura «durante» de C; {len(w)} escritura(s), todas exactamente una vez.",
              f"Evidencia aportada a mano por {rep_e.get('por')} (informe y /stats copiados del servidor de validación).",
              procedencia="manual")


def _ev_e(lect: list[dict], nid: str) -> dict:
    if len(lect) < 2:
        return _v("EN_CURSO", "Registro en marcha o sin empezar (hacen falta varias lecturas).")
    filas, malo = _registro_nodo(lect, nid)
    if malo:
        return _v("NO_CONCLUYENTE", malo[0].upper() + malo[1:] + ".")
    i_deg = next((k for k, (_, n) in enumerate(filas) if _fallo_obs(n) and n.get("estado") != "desconectado"), None)
    i_desc = next((k for k, (_, n) in enumerate(filas) if n.get("estado") == "desconectado"), None)
    if i_desc is None:
        return _v("EN_CURSO", "Todavía no se ha visto «Desconectado» (tras 3 fallos seguidos)."
                  + (f" Degradación vista a las {_fecha(filas[i_deg][0]['ts'])}." if i_deg is not None else ""))
    if i_deg is None or i_deg > i_desc:
        return _v("NO_CONCLUYENTE", "Se vio «Desconectado» sin haber observado antes la degradación (fallos sin confirmar): "
                  "la secuencia no está completa.")
    x_desc, n_desc = filas[i_desc]
    rec = None
    for k in range(i_desc + 1, len(filas)):
        x, n = filas[k]
        r_en = n.get("recuperado_en")
        if n.get("estado") in ("recuperado", "disponible") and r_en is not None and r_en >= (n_desc.get("caido_desde") or 0):
            rec = k
            break
    if rec is None:
        return _v("EN_CURSO", f"Degradación a las {_fecha(filas[i_deg][0]['ts'])} y «Desconectado» a las "
                  f"{_fecha(x_desc['ts'])}; falta la recuperación confirmada.")
    if filas[-1][1].get("estado") not in ("disponible", "recuperado"):
        return _v("EN_CURSO", "Hubo recuperación pero la última lectura no muestra el nodo disponible.")
    return _v("PASA", f"Nodo {nid}: degradación a las {_fecha(filas[i_deg][0]['ts'])}, «Desconectado» a las "
              f"{_fecha(x_desc['ts'])} y recuperación confirmada a las {_fecha(filas[rec][1]['recuperado_en'])}; registro "
              f"continuo de {round((filas[-1][0]['ts'] - filas[0][0]['ts']) / 60, 1)} min.")


def _ev_f(lect: list[dict], nid: str, marcas: list[dict]) -> dict:
    if len(lect) < 2:
        return _v("EN_CURSO", "Registro en marcha o sin empezar (hacen falta varias lecturas).")
    filas, malo = _registro_nodo(lect, nid)
    if malo:
        return _v("NO_CONCLUYENTE", malo[0].upper() + malo[1:] + ".")
    if any(n.get("estado") == "desconectado" for _, n in filas):
        return _v("FALLA", "La interrupción breve llegó a marcar «Desconectado».")
    if not marcas:
        return _v("EN_CURSO", "Falta marcar el momento del cierre: pulse «Ronaldo cierra ahora» cuando lo cierre.")
    m = marcas[-1]["ts"]
    w0, w1 = m + F_VENTANA[0], m + F_VENTANA[1]
    if filas[0][0]["ts"] > w0 or filas[-1][0]["ts"] < w1:
        return _v("EN_CURSO", f"El registro debe cubrir desde {abs(F_VENTANA[0])} s antes hasta {F_VENTANA[1]} s después del "
                  f"cierre marcado a las {_fecha(m)}.", procedencia="manual")
    en_v = [x["ts"] for x, n in filas if w0 <= x["ts"] <= w1 and _fallo_obs(n)]
    en_v += [n["ultimo_fallo"] for _, n in filas if n.get("ultimo_fallo") is not None and w0 <= n["ultimo_fallo"] <= w1]
    fuera = [x["ts"] for x, n in filas if not (w0 <= x["ts"] <= w1) and _fallo_obs(n)]
    if not en_v:
        return _v("NO_CONCLUYENTE", f"Ninguna comprobación del nodo observó el corte entre {_fecha(w0)} y {_fecha(w1)} "
                  "(el cierre pudo ser más corto que el intervalo entre sondas)."
                  + (f" Hubo fallos fuera de esa ventana ({_fecha(fuera[0])}), que no se pueden atribuir al cierre." if fuera else ""),
                  procedencia="manual")
    if filas[-1][1].get("estado") not in ("disponible", "recuperado"):
        return _v("EN_CURSO", "Se observó el fallo puntual; falta que el nodo vuelva a «Disponible».", procedencia="manual")
    return _v("PASA", f"Nodo {nid}: fallo observado a las {_fecha(min(en_v))}, {round(min(en_v) - m)} s después del cierre "
              f"marcado a las {_fecha(m)}; nunca «Desconectado» y de vuelta a «Disponible».",
              f"El momento del cierre lo marcó a mano {marcas[-1].get('por')}; el fallo lo midió Network Engine.",
              procedencia="manual")


def _ev_g(r: dict, nid: str) -> dict:
    evs, lect = r.get("evidencias") or [], r.get("lecturas") or []
    hora = next((x.get("hora_ts") for x in reversed(evs) if x.get("hora_ts")), None)
    if hora is None:
        return _v("SIN_EVIDENCIA", "Falta la hora del inicio de sesión de Ronaldo.", procedencia="manual")
    post = [x for x in lect if x["ts"] >= hora and x.get("procedencia") == "directa"]
    if not post:
        return _v("EN_CURSO", "Falta una lectura posterior al inicio de sesión.", procedencia="manual")
    x = post[-1]
    n = _nodo_de(x, nid)
    if not x.get("publicador_al_dia") or n is None or n.get("info_antigua"):
        return _v("NO_CONCLUYENTE", "En la lectura los nodos no se estaban actualizando o el nodo elegido no aparecía.",
                  procedencia="manual")
    if n.get("estado") not in ("disponible", "recuperado"):
        return _v("FALLA", f"Tras el inicio de sesión el nodo está «{n.get('disponibilidad')}».", procedencia="manual")
    arr = n.get("agente_arranco")
    if arr is None:
        return _v("NO_CONCLUYENTE", "Network Engine no informa de la hora de arranque del proceso agente (hace falta "
                  "Network Engine E25): sin ella no se distingue un arranque nuevo de un agente que ya estaba abierto.",
                  procedencia="manual")
    if arr < hora - G_ANTES_S:
        return _v("NO_CONCLUYENTE", f"El proceso agente lleva en marcha desde las {_fecha(arr)}, antes del inicio de sesión "
                  f"indicado ({_fecha(hora)}): no hubo arranque con ese inicio de sesión (¿la hora es correcta?).",
                  procedencia="manual")
    if arr > hora + G_DESPUES_S:
        return _v("NO_CONCLUYENTE", f"El proceso agente arrancó a las {_fecha(arr)}, {round((arr - hora) / 60)} min después "
                  "del inicio de sesión: no demuestra el arranque automático (¿se abrió a mano?).", procedencia="manual")
    return _v("PASA", f"Nodo {nid}: el proceso agente arrancó a las {_fecha(arr)} (medido por Network Engine), "
              f"{round(arr - hora)} s respecto al inicio de sesión de las {_fecha(hora)}, y el nodo está disponible.",
              "La hora del inicio de sesión la aportó una persona.", procedencia="manual")


def evaluar(pid: str, r: dict, todo: dict | None = None) -> dict:
    lect = r.get("lecturas") or []
    if pid == "A":
        return _ev_a(lect)
    if pid == "B":
        return _ev_b(lect)
    if pid == "C":
        return _ev_c(lect)
    if pid == "D":
        return _ev_d(r, todo or {})
    nid = r.get("nodo")
    if not nid:
        return _v("SIN_EVIDENCIA", "Elija primero el nodo que se va a validar (no se toma ninguno por defecto).")
    if pid == "E":
        return _ev_e(lect, nid)
    if pid == "F":
        return _ev_f(lect, nid, r.get("marcas") or [])
    if pid == "G":
        return _ev_g(r, nid)
    return _v("SIN_EVIDENCIA")


# ------------------------------------------------------------------------------------------------ API
def _vista(d: dict) -> list[dict]:
    out = []
    for pid, p in PRUEBAS.items():
        r = dict(d.get(pid) or {})
        for k, v in (("lecturas", []), ("evidencias", []), ("intentos", []), ("nodo", None), ("sid", None), ("marcas", [])):
            r.setdefault(k, v)
        out.append({"id": pid, **p, "veredicto": evaluar(pid, r, d), "lecturas": r["lecturas"][-40:],
                    "n_lecturas": len(r["lecturas"]), "evidencias": r["evidencias"][-5:], "intentos": len(r["intentos"]),
                    "nodo_elegido": r["nodo"], "sid": r["sid"], "marcas": r["marcas"][-3:]})
    return out


def _solo_lab():
    if not entorno.lab_enabled():
        raise HTTPException(404, "Solo laboratorio")


def _prueba(pid: str) -> str:
    pid = pid.upper()
    if pid not in PRUEBAS:
        raise HTTPException(404, "Prueba desconocida")
    return pid


def _con_almacen(fn):
    """Ejecuta ``fn(d)`` con el estado cargado y lo guarda; cualquier fallo de lectura o escritura se dice (503) sin
    perder lo anterior."""
    with _lock:
        try:
            d = _cargar()
            res = fn(d)
            _guardar(d)
            return res
        except AlmacenDanado as e:
            raise HTTPException(503, str(e)) from None
        except OSError as e:
            log.exception("validaciones: no se pudo guardar")
            raise HTTPException(503, f"No se pudo guardar ({type(e).__name__}); lo guardado antes sigue intacto. "
                                "Vuelva a intentarlo.") from None


def _nodos_actuales() -> list[dict]:
    from ..red_lectura import continuidad as rc
    try:
        nv = rc.nodos()
    except Exception:  # noqa: BLE001
        return []
    return [{"id": n.get("id"), "nombre": n.get("name")} for n in nv.get("nodes") or []]


@router.get("")
def listar(user: CurrentUser = Depends(require_admin)):
    _solo_lab()
    with _lock:
        try:
            d = _cargar()
        except AlmacenDanado as e:
            raise HTTPException(503, str(e)) from None
    return {"pruebas": _vista(d), "nodos": _nodos_actuales(), "registro_paso_s": REGISTRO_PASO_S,
            "nota": "El veredicto lo calcula el programa con las evidencias guardadas; no se puede aprobar a mano."}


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

    def f(d):
        r = _registro(d, pid)
        if PRUEBAS[pid].get("nodo") and not r["nodo"]:
            raise HTTPException(409, "Elija primero el nodo que se va a validar")
        if len(r["lecturas"]) >= MAX_LECTURAS:
            raise HTTPException(409, "Este intento ya tiene el máximo de lecturas: empiece un intento nuevo (el actual se "
                                "conserva completo)")
        r["lecturas"].append(x)
        return {"lectura": x, "veredicto": evaluar(pid, r, d)}
    return _con_almacen(f)


class NodoIn(BaseModel):
    nodo: str = Field(min_length=1, max_length=40)


@router.post("/{pid}/nodo")
def elegir_nodo(pid: str, body: NodoIn, request: Request, user: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    _solo_lab()
    pid = _prueba(pid)
    if not PRUEBAS[pid].get("nodo"):
        raise HTTPException(400, "Esta prueba no se hace sobre un nodo remoto")
    if body.nodo not in {n["id"] for n in _nodos_actuales()}:
        raise HTTPException(400, "Ese nodo no está en Network Engine")

    def f(d):
        r = _registro(d, pid)
        if r["nodo"] != body.nodo and (r["lecturas"] or r["evidencias"] or r["marcas"]):
            raise HTTPException(409, "Este intento ya tiene datos de otro nodo: empiece un intento nuevo para cambiarlo")
        r["nodo"] = body.nodo
        return {"nodo": body.nodo}
    res = _con_almacen(f)
    with db.session() as s:
        security.audit(s, user.username, "validacion_fisica_nodo", pid, {"nodo": body.nodo}, client_ip(request))
    return res


@router.post("/D/sesion")
def generar_sesion(request: Request, user: CurrentUser = Depends(require_admin)):
    _solo_lab()

    def f(d):
        r = _registro(d, "D")
        if r["sid"] and r["evidencias"]:
            raise HTTPException(409, "Este intento ya tiene evidencias: empiece un intento nuevo para otra sesión")
        r["sid"] = {"sid": "e25d-" + secrets.token_hex(6), "ts": round(time.time(), 1), "por": user.username}
        return r["sid"]
    return _con_almacen(f)


@router.post("/F/marca")
def marcar_cierre(request: Request, user: CurrentUser = Depends(require_admin)):
    _solo_lab()

    def f(d):
        r = _registro(d, "F")
        if not r["nodo"]:
            raise HTTPException(409, "Elija primero el nodo que se va a validar")
        if not r["lecturas"]:
            raise HTTPException(409, "Empiece el registro antes de marcar el cierre")
        m = {"ts": round(time.time(), 1), "por": user.username, "procedencia": "manual", "tipo": "cierre_agente"}
        r["marcas"].append(m)
        return {"marca": m, "veredicto": evaluar("F", r, d)}
    return _con_almacen(f)


class EvidenciaIn(BaseModel):
    texto: str = Field(min_length=1, max_length=MAX_EVIDENCIA)


@router.post("/{pid}/evidencia")
def evidencia(pid: str, body: EvidenciaIn, request: Request, user: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    _solo_lab()
    pid = _prueba(pid)
    if "evidencia" not in PRUEBAS[pid]["modo"]:
        raise HTTPException(400, "Esta prueba se demuestra con lecturas, no con texto")
    texto = body.texto.strip()
    e: dict[str, Any] = {"ts": round(time.time(), 1), "por": user.username, "procedencia": "manual", "texto": texto}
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

    def f(d):
        r = _registro(d, pid)
        if PRUEBAS[pid].get("nodo") and not r["nodo"]:
            raise HTTPException(409, "Elija primero el nodo que se va a validar")
        if len(r["evidencias"]) >= MAX_EVIDENCIAS:
            raise HTTPException(409, "Este intento ya tiene el máximo de evidencias: empiece un intento nuevo")
        r["evidencias"].append(e)
        return evaluar(pid, r, d)
    v = _con_almacen(f)
    with db.session() as s:
        security.audit(s, user.username, "validacion_fisica_evidencia", pid, {"veredicto": v["estado"]}, client_ip(request))
    return {"veredicto": v}


@router.post("/{pid}/nuevo-intento")
def nuevo_intento(pid: str, request: Request, user: CurrentUser = Depends(require_admin), db=Depends(get_db)):
    """Guarda el intento actual COMPLETO en su propio archivo y empieza de cero (nada se borra ni se recorta)."""
    _solo_lab()
    pid = _prueba(pid)

    def f(d):
        r = _registro(d, pid)
        cerrado = round(time.time(), 1)
        nombre = f"{pid}-{len(r['intentos']) + 1:03d}-{int(cerrado)}.json"
        completo = {"prueba": pid, "cerrado": cerrado, "por": user.username, "veredicto": evaluar(pid, r, d),
                    **{k: r[k] for k in ("lecturas", "evidencias", "nodo", "sid", "marcas")}}
        _escribir_atomico(_dir() / "intentos" / nombre, completo)      # primero el archivo del intento; después se vacía
        r["intentos"].append({"archivo": nombre, "cerrado": cerrado, "veredicto": completo["veredicto"]["estado"],
                              "lecturas": len(r["lecturas"]), "evidencias": len(r["evidencias"])})
        r["lecturas"], r["evidencias"], r["marcas"], r["sid"] = [], [], [], None
        return {"ok": True, "archivo": nombre}
    res = _con_almacen(f)
    with db.session() as s:
        security.audit(s, user.username, "validacion_fisica_nuevo_intento", pid, {"archivo": res["archivo"]},
                       client_ip(request))
    return res
