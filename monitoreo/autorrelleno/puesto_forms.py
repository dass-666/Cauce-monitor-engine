"""E12 · Del expediente de Monitor al puesto Forms del laboratorio, sin archivos JSON intermedios.

El operador elige el expediente en Monitor, elige un perfil de formulario APROBADO en Forms y pulsa «Preparar en
Forms». Monitor le pasa al puesto Forms local (API de su interfaz, 127.0.0.1) SOLO los datos del modelo plano que
ese perfil usa (minimización), y Forms abre el formulario, rellena y verifica. NO envía: el envío sigue la modalidad
de Forms (manual, supervisada con ENVIAR o lote automático del portal propio) y su registro de operaciones.

Puertas, en este orden (la primera que falla corta y no sale ningún dato de Monitor):
1. Laboratorio: nunca en producción (`entorno.lab_enabled()`).
2. Puesto configurado por quien abre el laboratorio: `MONITOREO_FORMS_PUESTO_URL` = http://127.0.0.1:<puerto> o
   http://localhost:<puerto>. Cualquier otra dirección se rechaza (los datos no salen del equipo).
3. El usuario puede ver ESE expediente (administrador u operador asignado) y el expediente no está anonimizado ni
   cerrado.
4. Consentimiento vigente de la persona, SIEMPRE (como el adaptador de Ventanilla): sin él no viaja ningún dato.
5. El perfil existe en Forms y está aprobado (Forms lo vuelve a comprobar al preparar).

Lo que se guarda en Monitor: un evento del expediente y una línea de auditoría con el perfil, si Forms dejó el
formulario verificado y los NOMBRES de los datos que faltaban. Nunca valores.

Igual que el adaptador de Ventanilla, esto es solo de laboratorio: el proceso de Forms corre con el mismo usuario de
Windows que Monitor y no está aislado (`conector.aislamiento.puede_lanzar()` sigue en False). Solo datos ficticios.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import urllib.error
import urllib.request
from datetime import datetime
from urllib.parse import quote, urlsplit

from .. import entorno, security
from ..captura import consentimiento as cs
from ..captura import expedientes as ex
from ..models import Expediente

VARIABLE = "MONITOREO_FORMS_PUESTO_URL"
VARIABLE_SECRETO = "MONITOREO_FORMS_PUESTO_SECRETO_FILE"
# Modelo plano del expediente que entiende Forms (mismos nombres que las columnas de Monitor).
MODELO = ("nombre", "nombres", "apellidos", "fecha_nacimiento", "telefono", "correo", "id_externo", "id_registro_previo", "folio_anterior",
          "tipo_tramite", "operacion", "region", "sucursal", "fecha_solicitada", "fechas_desde", "fechas_hasta", "modo")
_PERFIL = re.compile(r"[a-z0-9_]{1,40}")
TIEMPO_S = 150.0


class Negado(Exception):
    def __init__(self, codigo: str, mensaje: str, status: int = 409):
        super().__init__(mensaje)
        self.codigo, self.mensaje, self.status = codigo, mensaje, status


def url_puesto() -> str | None:
    """La dirección del puesto, solo si es local. None si no está configurado o no es válido."""
    v = (os.environ.get(VARIABLE) or "").strip().rstrip("/")
    if not v:
        return None
    u = urlsplit(v)
    if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost") or not u.port or u.path not in ("", "/"):
        return None
    return f"http://{u.hostname}:{u.port}"


def secreto_puesto() -> str | None:
    """E14 (revisión de seguridad): secreto compartido SOLO entre este Monitor y el puesto Forms que le corresponde.
    Con el puesto aislado activo es el de ESA sesión (lo generó Monitor y solo lo tiene el Forms que lanzó); si no, el
    del archivo `MONITOREO_FORMS_PUESTO_SECRETO_FILE` que escribe quien abre el laboratorio. None = sin secreto."""
    from . import puesto_seguro as ps
    s = ps.secreto_sesion()
    if s:
        return s
    ruta = (os.environ.get(VARIABLE_SECRETO) or "").strip()
    if not ruta:
        return None
    try:
        s = open(ruta, encoding="utf-8").read().strip()
    except OSError:
        raise Negado("FORMS_NO_AUTENTICADO", "No se pudo leer el secreto del puesto Forms: no se envía nada.", 503) from None
    if len(s) < 32:
        raise Negado("FORMS_NO_AUTENTICADO", "El secreto del puesto Forms no es válido: no se envía nada.", 503)
    return s


def _pedir(metodo: str, ruta: str, cuerpo=None, tiempo: float = 10.0):
    base = url_puesto()
    if base is None:
        raise Negado("FORMS_NO_CONFIGURADO", "El puesto Forms del laboratorio no está configurado en este Monitor.", 503)
    cab = {"Content-Type": "application/json"}
    secreto = secreto_puesto()
    reto = None
    if secreto:
        # Monitor se identifica (X-Cauce-Monitor) y exige que quien responde demuestre tener el mismo secreto:
        # HMAC del reto. Otro programa que ocupe el puerto de Forms no puede responderlo.
        reto = secrets.token_urlsafe(24)
        cab.update({"X-Cauce-Monitor": secreto, "X-Cauce-Reto": reto})
    req = urllib.request.Request(base + ruta, method=metodo, headers=cab,
                                 data=None if cuerpo is None else json.dumps(cuerpo).encode("utf-8"))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))      # nunca por un proxy del sistema

    def comprobar(cabeceras) -> None:
        if not secreto:
            return
        esperado = hmac.new(secreto.encode("utf-8"), reto.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(str(cabeceras.get("X-Cauce-Prueba") or ""), esperado):
            raise Negado("FORMS_NO_AUTENTICADO", "Quien responde en la dirección del puesto Forms no demostró ser el "
                         "Forms de este laboratorio: no se envía ningún dato.", 502)
    try:
        with opener.open(req, timeout=tiempo) as r:
            comprobar(r.headers)
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        comprobar(e.headers)
        try:
            cuerpo_e = json.loads(e.read() or b"null")
        except ValueError:
            cuerpo_e = None
        return e.code, cuerpo_e
    except (OSError, ValueError) as e:
        raise Negado("FORMS_NO_RESPONDE", f"El puesto Forms no responde ({type(e).__name__}). ¿Está abierto?", 503) from e


def _detalle_forms(cuerpo) -> str:
    d = (cuerpo or {}).get("detail") if isinstance(cuerpo, dict) else None
    if isinstance(d, str):
        try:
            d = json.loads(d).get("detalle") or d
        except (ValueError, AttributeError):
            pass
    return str(d or "sin detalle")[:300]


def _aislado() -> dict:
    from . import puesto_seguro as ps
    return {"exigido": ps.exigido(), "activo": ps.activo()}


def estado() -> dict:
    """Para la ficha del expediente: si el puesto está disponible y qué perfiles tiene (sin datos personales)."""
    if not entorno.lab_enabled():
        return {"disponible": False, "motivo": "Solo en laboratorio."}
    if url_puesto() is None:
        return {"disponible": False, "motivo": "El puesto Forms del laboratorio no está configurado en este Monitor."}
    ais_ = _aislado()
    if ais_["exigido"] and not ais_["activo"]:
        return {"disponible": False, "aislado": ais_, "motivo": "El puesto Forms aislado no está abierto. Un "
                "administrador lo abre desde «Estado de Cauce»."}
    try:
        st, perfiles = _pedir("GET", "/api/perfiles-formulario")
        _, modalidad = _pedir("GET", "/api/modalidad")
    except Negado as e:
        return {"disponible": False, "motivo": e.mensaje}
    if st != 200 or not isinstance(perfiles, list):
        return {"disponible": False, "motivo": f"Forms respondió {st} al pedir sus perfiles."}
    return {"disponible": True, "url": url_puesto() + "/", "aislado": _aislado(),
            "modalidad": (modalidad or {}).get("modalidad") if isinstance(modalidad, dict) else None,
            "perfiles": [{"archivo": p.get("archivo"), "nombre": p.get("nombre"), "url": p.get("url"),
                          "estado": p.get("estado")} for p in perfiles if isinstance(p, dict)]}


def _plano(exp: Expediente, rutas: set[str]) -> dict:
    out = {}
    if rutas & {"nombres", "apellidos"}:
        # E15: si el expediente no tiene las partes, Forms las deriva de «nombre» SOLO sin ambigüedad (o las pide)
        rutas = rutas | {"nombre"}
    for k in MODELO:
        if k not in rutas:
            continue
        v = getattr(exp, k, None)
        if v is None or v == "":
            continue
        out[k] = v.isoformat() if hasattr(v, "isoformat") else v
    return out


def _exigir_puesto_aislado() -> None:
    """E14: con MONITOREO_PUESTO_SEGURO=1 ningún dato sale hacia un Forms que no arrancó Monitor por la puerta de
    seguridad (firma vigente + sonda como la cuenta + proxy con credencial temporal) y que sigue ACTIVO en su puerto."""
    from . import puesto_seguro as ps
    if not ps.exigido():
        return
    if not ps.activo():
        raise Negado("PUESTO_NO_AISLADO", "El puesto Forms aislado no está activo: ábralo desde «Estado de Cauce» "
                     "(Monitor comprueba el aislamiento y lo arranca con la cuenta restringida).", 409)
    u = urlsplit(url_puesto() or "")
    if u.port != ps.puerto_forms():
        raise Negado("PUESTO_NO_AISLADO", "La dirección del puesto Forms configurada no es la del puesto aislado.", 409)


def _veredicto(r) -> dict | None:
    """E14: el veredicto de Forms para formularios de varias etapas (sin valores: código, motivo, etapa, NOMBRES de campos)."""
    e = (r or {}).get("etapas") if isinstance(r, dict) else None
    v = (e or {}).get("veredicto") if isinstance(e, dict) else None
    if not isinstance(v, dict):
        return None
    return {"veredicto": v.get("veredicto"), "motivo": v.get("motivo"), "detalle": str(v.get("detalle") or "")[:200],
            "etapa": v.get("etapa"), "campos": [str(c)[:80] for c in (v.get("campos") or [])][:10],
            "etapas": len(e.get("ruta") or e.get("etapas") or []), "lista_para_envio": bool(e.get("lista_para_envio"))}


def preparar(db, eid: int, perfil: str, user, now: datetime, ip: str = "", por_etapas: bool = False,
             solo_verificar: bool = False) -> dict:
    if not entorno.lab_enabled():
        raise Negado("SOLO_LABORATORIO", "Preparar en Forms desde Monitor solo existe en el laboratorio.", 403)
    if url_puesto() is None:
        raise Negado("FORMS_NO_CONFIGURADO", "El puesto Forms del laboratorio no está configurado en este Monitor.", 503)
    if not _PERFIL.fullmatch(perfil or ""):
        raise Negado("PERFIL_INVALIDO", "Nombre de perfil no válido.", 422)
    _exigir_puesto_aislado()
    # 5 (primero la consulta a Forms, que no lleva datos): qué datos usa el perfil y si está aprobado
    st, det = _pedir("GET", "/api/perfiles-formulario/" + quote(perfil))
    if st != 200 or not isinstance(det, dict):
        raise Negado("PERFIL_NO_ENCONTRADO", f"Forms no tiene el perfil «{perfil}» ({st}).", 404)
    if det.get("estado") != "aprobado":
        raise Negado("PERFIL_NO_APROBADO", f"El perfil «{perfil}» está «{det.get('estado')}»: apruébelo en Forms antes.")
    rutas = {c.get("ruta") for c in det.get("campos") or [] if isinstance(c, dict)}
    manuales = {str(c.get("logico")) for c in det.get("campos") or [] if isinstance(c, dict) and c.get("ruta") == "@manual"}
    with db.session() as s:
        exp = s.get(Expediente, eid)
        if exp is None or not ex.puede_ver(user, exp):
            raise Negado("EXPEDIENTE_NO_ENCONTRADO", "Expediente no encontrado.", 404)
        if exp.anonimizado_en is not None:
            raise Negado("ANONIMIZADO", "El expediente está anonimizado: ya no tiene datos que preparar.")
        if exp.estado not in ex.ACTIVOS:
            raise Negado("ESTADO_NO_PERMITIDO", f"El expediente está {exp.estado}: solo se preparan expedientes activos.")
        if cs.vigente(s, exp, now) is None:
            m = cs.motivo_bloqueo(s, exp, now)
            raise Negado(m["codigo"], m["mensaje"])
        datos, codigo, ref = _plano(exp, rutas), exp.codigo, exp.id_registro_previo
    if ref:
        # E15: lo que Forms ya recibió (o tiene por revisar) no se vuelve a preparar, se pida desde donde se pida
        v = _resultado(ref, codigo)["veredicto"]
        if v in ("RECIBIDO", "DUPLICADO"):
            raise Negado("YA_RECIBIDO", "El portal ya recibió el formulario de este expediente: no se prepara otra vez.")
        if v == "POR_REVISAR":
            raise Negado("POR_REVISAR", "Hay un envío de este expediente con resultado incierto: revíselo en Forms antes.")
    cuerpo = {"perfil": perfil, "expediente": datos}
    if ref and "id_registro_previo" not in datos:
        cuerpo["referencia"] = ref       # E15: para enlazar la operación con el expediente; Forms no la escribe en la página
    if solo_verificar:
        cuerpo["solo_verificar"] = True      # E15 · Ventanilla: Forms comprueba con la página real y no deja nada para enviar
    if por_etapas:
        cuerpo["por_etapas"] = True          # Forms avanza con «Siguiente» y se detiene si necesita a una persona
    st, r = _pedir("POST", "/api/expediente/preparar", cuerpo, tiempo=TIEMPO_S)
    ok = st == 200 and isinstance(r, dict)
    faltan = list((r or {}).get("faltan") or []) if ok else []
    campos = []
    if ok:
        for x in ((r.get("report") or {}).get("results") or []):
            if isinstance(x, dict):
                campos.append({"campo": x.get("field_key") or x.get("key"), "estado": x.get("status"),
                               "detalle": (x.get("detail") or "")[:160]})
    resultado = {"ok": ok, "perfil": perfil, "expediente": codigo, "forms_status": st,
                 "verificado": bool(ok and (r.get("report") or {}).get("ok")),
                 "envio_permitido": bool(ok and r.get("envio_permitido")), "faltan": faltan,
                 "estructura_coincide": (r.get("estructura") or {}).get("coincide") if ok else None,
                 "campos": campos, "enviados": sorted(datos), "forms_url": url_puesto() + "/",
                 "motivo": None if ok else _detalle_forms(r),
                 "por_etapas": bool(por_etapas), "veredicto": _veredicto(r) if ok else None,
                 "solo_verificacion": bool(solo_verificar),
                 "manuales": sorted(manuales),
                 # lo de captura manual (no está en Monitor: lo teclea el operador) no cuenta como dato que falta
                 "verificado_sin_diferencias": bool(ok and (r.get("report") or {}).get("ok") and not [f for f in faltan if f not in manuales])}
    with db.session() as s:
        v = resultado["veredicto"] or {}
        ex.evento(s, eid, "FORMULARIO_PREPARADO", user.username, now, via="forms_puesto", perfil=perfil, ok=ok,
                  por_etapas=bool(por_etapas), solo_verificacion=bool(solo_verificar), veredicto=v.get("veredicto"), motivo_veredicto=v.get("motivo"),
                  verificado=resultado["verificado"], envio_permitido=resultado["envio_permitido"], faltan=faltan,
                  datos=sorted(datos), forms_status=st)
        security.audit(s, user.username, "forms_puesto_preparar", codigo,
                       {"perfil": perfil, "ok": ok, "verificado": resultado["verificado"], "faltan": faltan,
                        "datos": sorted(datos)}, ip=ip)
    return resultado


# ------------------------------------------------------------------------------------------- E13: conciliación
ESTADOS_FORMS = ("confirmada", "incierta", "rechazada", "bloqueada", "en_curso", "revisada", "interrumpida")


def conciliar(db, eid: int, user, now: datetime, ip: str = "") -> dict:
    """Trae del puesto Forms el resultado del envío de ESTE expediente y lo deja en su historial.

    Forms identifica cada operación con la referencia estable del expediente (el «Número de expediente» del portal, que
    en Monitor es `id_registro_previo`). Se guarda solo: operación, estado, folio, si el acuse es verificable y si está
    pendiente de revisión. Nunca valores personales. Un resultado incierto o en revisión NO se da por recibido."""
    if not entorno.lab_enabled():
        raise Negado("SOLO_LABORATORIO", "Conciliar con Forms desde Monitor solo existe en el laboratorio.", 403)
    with db.session() as s:
        exp = s.get(Expediente, eid)
        if exp is None or not ex.puede_ver(user, exp):
            raise Negado("EXPEDIENTE_NO_ENCONTRADO", "Expediente no encontrado.", 404)
        ref, codigo = exp.id_registro_previo, exp.codigo
    if not ref:
        raise Negado("SIN_REFERENCIA", "El expediente no tiene «registro previo»: Forms no puede asociar su envío.")
    out = _resultado(ref, codigo)
    resumen, veredicto = out["operaciones"], out["veredicto"]
    with db.session() as s:
        ex.evento(s, eid, "RESULTADO_FORMULARIO", user.username, now, via="forms_puesto", veredicto=veredicto,
                  folio=out["folio"], operaciones=[r["operacion"] for r in resumen])
        security.audit(s, user.username, "forms_puesto_conciliar", codigo, {"veredicto": veredicto, "n": len(resumen)}, ip=ip)
    return out


def _resultado(ref: str, codigo: str) -> dict:
    """Qué consta en Forms para la referencia de UN expediente (sin escribir nada en Monitor)."""
    # Forms guarda la referencia como HMAC y solo la devuelve al preguntar por ella: se concilia expediente por expediente
    st, d = _pedir("GET", "/api/operaciones?referencia=" + quote(ref, safe=""))
    if st != 200 or not isinstance(d, dict):
        raise Negado("FORMS_NO_RESPONDE", f"Forms respondió {st} al pedir sus operaciones.", 503)
    ops = [o for o in d.get("operaciones") or [] if isinstance(o, dict)]
    if ops and all("referencia" not in o for o in ops):
        raise Negado("FORMS_SIN_REFERENCIAS", "Este Forms no informa a qué expediente pertenece cada operación: "
                     "actualícelo para conciliar.", 501)
    mias = sorted((o for o in ops if str(o.get("referencia") or "") == ref), key=lambda o: str(o.get("creada") or ""))
    resumen = [{"operacion": o.get("id"), "estado": o.get("estado") if o.get("estado") in ESTADOS_FORMS else "otro",
                "folio": o.get("folio"), "verificable": bool(o.get("verificable")),
                "por_revisar": o.get("situacion") not in (None, "cerrada") or o.get("estado") in ("incierta", "revisada"),
                "creada": o.get("creada"),
                "cita_verificada": o.get("motivo") == "verificado_por_consulta_lectura"} for o in mias]
    confirmadas = [r for r in resumen if r["estado"] == "confirmada" and r["folio"]]
    if len(confirmadas) > 1:
        veredicto = "DUPLICADO"           # dos recepciones del mismo expediente: lo revisa una persona
    elif confirmadas:
        veredicto = "RECIBIDO"
    elif any(r["por_revisar"] for r in resumen):
        veredicto = "POR_REVISAR"
    elif resumen:
        veredicto = "NO_RECIBIDO"
    else:
        veredicto = "SIN_ENVIO"
    verificada = confirmadas[0]["operacion"] if len(confirmadas) == 1 and confirmadas[0]["cita_verificada"] else None
    return {"expediente": codigo, "veredicto": veredicto, "folio": confirmadas[0]["folio"] if len(confirmadas) == 1 else None,
            "operacion_verificada": verificada, "operaciones": resumen}


# ------------------------------------------------------------------------------------------- E15: citas verificadas
_LOCALES = ("http://127.0.0.1", "http://localhost")


def citas_verificadas() -> dict:
    """Citas que Forms confirmó con una CONSULTA DE SOLO LECTURA del sistema de citas de laboratorio (origen local).
    Distintas de un formulario «recibido» (acuse del envío). Solo folio, servicio, fecha, hora, zona y qué se comprobó."""
    if not entorno.lab_enabled():
        raise Negado("SOLO_LABORATORIO", "Las citas verificadas de Forms solo existen en el laboratorio.", 403)
    st, d = _pedir("GET", "/api/operaciones?verificadas=1")
    if st != 200 or not isinstance(d, dict):
        raise Negado("FORMS_NO_RESPONDE", f"Forms respondió {st} al pedir las citas verificadas.", 503)
    out = []
    for o in d.get("operaciones") or []:
        if not (isinstance(o, dict) and o.get("estado") == "confirmada" and o.get("motivo") == "verificado_por_consulta_lectura"
                and str(o.get("origen") or "").startswith(_LOCALES)):
            continue          # un Forms anterior ignora el filtro y devuelve otras: aquí se vuelve a comprobar
        cita, conc = o.get("cita") or {}, o.get("conciliacion") or {}
        out.append({"operacion": o.get("id"), "folio": o.get("folio"), "perfil": o.get("perfil"),
                    "verificada": o.get("actualizada"),
                    "cita": {k: str(cita[k])[:60] for k in ("servicio", "fecha", "hora", "zona") if cita.get(k)},
                    "comprobado": [str(x)[:20] for x in conc.get("comprobado") or []][:8]})
    return {"citas": sorted(out, key=lambda c: str(c["verificada"]), reverse=True)}


# ------------------------------------------------------------------------------------------- E15: cola de expedientes
MAX_COLA = 300


def cola(db, user, ids: list[int]) -> dict:
    """Situación en Forms de VARIOS expedientes a la vez, para la pantalla «Cola de Forms» (solo lectura: no escribe en
    el historial). Solo los que el usuario puede ver. Un expediente ya recibido, por revisar o duplicado NO se vuelve a
    preparar desde la cola: es la protección contra duplicados de esta pantalla (Forms, además, bloquea el reenvío)."""
    if not entorno.lab_enabled():
        raise Negado("SOLO_LABORATORIO", "La cola de Forms solo existe en el laboratorio.", 403)
    filas = []
    with db.session() as s:
        for eid in list(dict.fromkeys(ids))[:MAX_COLA]:
            exp = s.get(Expediente, eid)
            if exp is None or not ex.puede_ver(user, exp) or exp.anonimizado_en is not None:
                continue
            filas.append((exp.id, exp.codigo, exp.id_registro_previo, exp.estado))
    trab = _trabajo()
    out = []
    for eid, codigo, ref, estado in filas:
        r = {"id": eid, "codigo": codigo, "estado": estado}
        if not ref:
            r.update(veredicto="SIN_REFERENCIA", preparable=False)
        else:
            try:
                v = _resultado(ref, codigo)
                r.update(veredicto=v["veredicto"], folio=v["folio"], operacion_verificada=v.get("operacion_verificada"))
            except Negado as e:
                return {"disponible": False, "motivo": e.mensaje, "expedientes": []}
            r["preparable"] = v["veredicto"] in ("SIN_ENVIO", "NO_RECIBIDO") and estado in ex.ACTIVOS
            if v["veredicto"] in ("SIN_ENVIO", "NO_RECIBIDO"):
                r.update(_en_forms(trab, ref))
        out.append(r)
    return {"disponible": True, "expedientes": out}


# ------------------------------------------------------------------------------------------- E15: confirmar desde la Cola
def _trabajo() -> dict:
    """Lo que Forms tiene preparado ahora (perfil, referencia, último relleno; sin valores). {} si no responde."""
    try:
        st, d = _pedir("GET", "/api/trabajo")
    except Negado:
        return {}
    return d if st == 200 and isinstance(d, dict) else {}


def _en_forms(trab: dict, ref: str) -> dict:
    """Si ESTE expediente es el que Forms tiene rellenado: PREPARADO (verificado, falta ENVIAR) o CON_DIFERENCIAS
    (Forms no lo enviará), con los campos que no cuadran. Se comprueba contra Forms en cada consulta: sobrevive a recargar
    la página de Monitor y nunca muestra «preparado» algo que Forms ya no tiene."""
    prep = trab.get("expediente_preparado") or {}
    if not ref or prep.get("referencia") != ref or not trab.get("en_curso"):
        return {}
    rel = trab.get("ultimo_relleno") or {}
    ok = bool(rel.get("ok")) and not prep.get("faltan") and not rel.get("bloqueado")
    return {"en_forms": "PREPARADO" if ok else "CON_DIFERENCIAS", "perfil": prep.get("perfil"),
            "diferencias": [str(x)[:140] for x in (rel.get("campos_con_diferencias") or [])][:10],
            "faltan": [str(x)[:40] for x in (prep.get("faltan") or [])][:10]}


def _url_perfil(perfil: str | None) -> str | None:
    try:
        st, d = _pedir("GET", "/api/perfiles-formulario")
    except Negado:
        return None
    if st != 200 or not isinstance(d, list):
        return None
    p = next((x for x in d if isinstance(x, dict) and perfil and perfil in (x.get("perfil"), x.get("archivo"))), None)
    return p.get("url") if p else None


def _exigir_red_fiable(perfil: str | None) -> None:
    """E17b: un envío a un portal que depende de internet (no local) solo sale con mediciones REALES de Network Engine,
    red utilizable y estable (no sin medir, ni sin conexión, ni recuperándose de un corte). Se comprueba ANTES de pedir
    nada a Forms: no queda ningún envío a medias. Solo con el puesto aislado (la integración de E17b)."""
    from . import puesto_seguro as ps
    if not ps.exigido():
        return
    from ..red_lectura import emisor as em
    url = _url_perfil(perfil)
    if not em.depende_de_internet(url):
        return
    ok, motivo, _det = em.red_para_enviar(os.environ)
    if not ok:
        raise Negado("RED_NO_FIABLE", motivo + " No se ha enviado nada; el expediente sigue preparado.", 409)


def enviar(db, eid: int, frase: str, user, now: datetime, ip: str = "") -> dict:
    """Confirmación supervisada desde la Cola: la persona escribe ENVIAR en Monitor y Forms pulsa el botón de envío de
    ESE expediente (solo si es el que tiene preparado y verificado). Una confirmación por expediente. Después se trae el
    resultado de Forms y queda en el historial. Un resultado incierto no se repite."""
    if not entorno.lab_enabled():
        raise Negado("SOLO_LABORATORIO", "Confirmar envíos desde Monitor solo existe en el laboratorio.", 403)
    if frase != "ENVIAR":
        raise Negado("FRASE", "Para enviar, escriba exactamente ENVIAR.", 422)
    _exigir_puesto_aislado()
    with db.session() as s:
        exp = s.get(Expediente, eid)
        if exp is None or not ex.puede_ver(user, exp):
            raise Negado("EXPEDIENTE_NO_ENCONTRADO", "Expediente no encontrado.", 404)
        if exp.estado not in ex.ACTIVOS:
            raise Negado("ESTADO_NO_PERMITIDO", f"El expediente está {exp.estado}: no se envía.")
        ref, codigo = exp.id_registro_previo, exp.codigo
    if not ref:
        raise Negado("SIN_REFERENCIA", "El expediente no tiene «registro previo»: Forms no puede asociar su envío.")
    if _resultado(ref, codigo)["veredicto"] not in ("SIN_ENVIO", "NO_RECIBIDO"):
        raise Negado("YA_ENVIADO", "Este expediente ya tiene un envío recibido o por revisar: no se envía otra vez.")
    sit = _en_forms(_trabajo(), ref)
    if sit.get("en_forms") != "PREPARADO":
        raise Negado("NO_PREPARADO", "Forms no tiene este expediente preparado y verificado: prepárelo de nuevo." if not sit
                     else "El formulario quedó con diferencias: Forms no lo envía. Corrija los datos y prepárelo otra vez.")
    _exigir_red_fiable(sit.get("perfil"))
    st, r = _pedir("POST", "/api/expediente/enviar", {"referencia": ref, "frase": "ENVIAR"}, tiempo=TIEMPO_S)
    with db.session() as s:
        ex.evento(s, eid, "ENVIO_CONFIRMADO", user.username, now, via="forms_puesto", forms_status=st,
                  estado=((r or {}).get("operacion") or {}).get("estado") if isinstance(r, dict) else None)
        security.audit(s, user.username, "forms_puesto_enviar", codigo, {"forms_status": st}, ip=ip)
    if st != 200 or not isinstance(r, dict):
        raise Negado("FORMS_NO_ENVIO", _detalle_forms(r) or f"Forms respondió {st}.", 409 if st in (403, 404, 409) else 503)
    resultado = conciliar(db, eid, user, now, ip=ip)
    return {"expediente": codigo, "nota": r.get("nota"), "confirmado_recepcion": bool(r.get("confirmado_recepcion")),
            "veredicto": resultado["veredicto"], "folio": resultado["folio"]}
