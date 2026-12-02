"""Observador universal · fuentes web configurables por URL (sin código por proveedor).

Una fuente web es una fila de `observadores_config` con `url` y `perfil` (migración 0018). El supervisor de
observadores la arranca, la mantiene viva (arrendamiento entre procesos, relanzamiento, límites) y la restaura tras
reiniciar, exactamente como al observador del calendario del laboratorio. El navegador lo pone
`scripts/observador_web.js`, que habla el MISMO protocolo de líneas (INICIAL / CELDA / VISTA / LATIDO): lo que emite
pasa por `observaciones.registrar` (deduplicación por sucursal|trámite|fecha) y `coincidencias` como siempre.

Perfil (configuración, no código; lo escribe y valida una persona con `probar()` antes de activarlo):

  zona            selector CSS de la parte de la página que se observa (obligatorio)
  elemento        selector de cada turno/día/celda dentro de la zona (obligatorio)
  fecha           regla de extracción + "formato": ISO | DD/MM/AAAA | DD-MM-AAAA | AAAA/MM/DD   (obligatoria)
  estado          regla + listas "disponible" y "no_disponible" (textos exactos, sin mayúsculas/acentos de diferencia).
                  Sin regla de estado: un elemento presente = DISPONIBLE. Un texto que no está en ninguna lista NO se
                  interpreta: el elemento se ignora y se cuenta como «no reconocido».
  libres, hora, ubicacion   reglas opcionales
  ubicaciones     tabla EXPLÍCITA texto de ubicación -> código de sucursal. Lo que no esté en la tabla se ignora (no se
                  adivinan equivalencias). Sin regla de ubicación, todo va a la sucursal fija de la fuente.
  ignorar         selectores de ruido (relojes, anuncios, animaciones): sus cambios no cuentan y se tapan en la captura
  estabilidad_ms  un cambio tiene que mantenerse este tiempo antes de registrarse (filtra parpadeos y animaciones)
  sesion_perdida  selector cuya presencia indica que la sesión de consulta caducó (se reabre la página)

  Regla de extracción: {"selector": opcional (si falta, el propio elemento), "atributo": opcional (si falta, el texto),
                        "patron": expresión regular opcional (se toma el primer grupo, o todo lo que coincide)}

Controles de acceso: si la página muestra un CAPTCHA, pide iniciar sesión o responde 401/403/429, el observador se
DETIENE con ese motivo (no se reintenta ni se intenta sortear). Las navegaciones que no son GET (envío de formularios)
se bloquean siempre: observar no envía nada.

Sitios: 127.0.0.1/localhost (laboratorio) se admiten siempre fuera de producción. Cualquier otro host exige a la vez:
https, que el host esté en MONITOREO_OBSERVADOR_HOSTS (lo escribe quien instala, no la fuente) y una autorización
escrita vigente en la fuente (ref, huella SHA-256 del documento y vigente_hasta).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select

from .. import navegador

ROOT = Path(__file__).resolve().parents[2]
SCRIPT_WEB = ROOT / "scripts" / "observador_web.js"
VARIABLE_HOSTS = "MONITOREO_OBSERVADOR_HOSTS"
PREFIJO = "web|"
FORMATOS = ("ISO", "DD/MM/AAAA", "DD-MM-AAAA", "AAAA/MM/DD", "TEXTO")     # TEXTO (E15): mes en letra, es/en
_NOMBRE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")
_SUCURSAL = re.compile(r"^[A-Z0-9][A-Z0-9_-]{0,31}$")
_TRAMITE = re.compile(r"^[a-z0-9_]{1,32}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
LOCALES = ("127.0.0.1", "localhost")


class FuenteInvalida(ValueError):
    def __init__(self, campo: str, mensaje: str):
        super().__init__(f"{campo}: {mensaje}")
        self.campo, self.mensaje = campo, mensaje


def clave(nombre: str) -> str:
    return PREFIJO + nombre


def es_web(c) -> bool:
    return bool(getattr(c, "url", None))


# ---------------------------------------------------------------- validación
def _texto(v, campo: str, n: int = 200, obligatorio: bool = True) -> str | None:
    if v is None or v == "":
        if obligatorio:
            raise FuenteInvalida(campo, "es obligatorio")
        return None
    if not isinstance(v, str) or len(v) > n or any(ord(ch) < 32 for ch in v):
        raise FuenteInvalida(campo, f"debe ser un texto de hasta {n} caracteres")
    return v


def _regla(r, campo: str, obligatoria: bool = False) -> dict | None:
    if r is None:
        if obligatoria:
            raise FuenteInvalida(campo, "falta la regla de extracción")
        return None
    if not isinstance(r, dict) or set(r) - {"selector", "atributo", "patron", "formato", "disponible", "no_disponible"}:
        raise FuenteInvalida(campo, "regla con claves desconocidas")
    out = {"selector": _texto(r.get("selector"), f"{campo}.selector", obligatorio=False),
           "atributo": _texto(r.get("atributo"), f"{campo}.atributo", 60, obligatorio=False),
           "patron": _texto(r.get("patron"), f"{campo}.patron", 200, obligatorio=False)}
    if out["atributo"] and not re.fullmatch(r"[A-Za-z_:][A-Za-z0-9_:.-]*", out["atributo"]):
        raise FuenteInvalida(f"{campo}.atributo", "no es un nombre de atributo")
    if out["patron"]:
        try:
            re.compile(out["patron"])
        except re.error as e:
            raise FuenteInvalida(f"{campo}.patron", f"expresión regular inválida ({e})") from e
        if re.search(r"\(\?[<P=!]", out["patron"]):
            raise FuenteInvalida(f"{campo}.patron", "use solo grupos simples (la misma expresión corre en el navegador)")
    return {k: v for k, v in out.items() if v is not None}


def _lista(v, campo: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or len(v) > 30:
        raise FuenteInvalida(campo, "debe ser una lista (máximo 30)")
    return [_texto(x, campo, 80) for x in v]


def validar_perfil(p, sucursal_fija: str | None) -> dict:
    if not isinstance(p, dict):
        raise FuenteInvalida("perfil", "debe ser un objeto")
    desconocidas = set(p) - {"zona", "elemento", "fecha", "estado", "libres", "hora", "ubicacion", "ubicaciones",
                             "ignorar", "estabilidad_ms", "sesion_perdida", "nota", "horario", "zona_horaria",
                             "disponibilidad_api"}
    if desconocidas:
        raise FuenteInvalida("perfil", f"claves desconocidas: {', '.join(sorted(desconocidas))}")
    out = {"zona": _texto(p.get("zona"), "perfil.zona"), "elemento": _texto(p.get("elemento"), "perfil.elemento")}
    out["fecha"] = _regla(p.get("fecha"), "perfil.fecha", obligatoria=True)
    fmt = (p.get("fecha") or {}).get("formato", "ISO")
    if fmt not in FORMATOS:
        raise FuenteInvalida("perfil.fecha.formato", f"use uno de {', '.join(FORMATOS)}")
    out["fecha"]["formato"] = fmt
    if p.get("estado") is not None:
        e = _regla(p["estado"], "perfil.estado")
        e["disponible"] = _lista(p["estado"].get("disponible"), "perfil.estado.disponible")
        e["no_disponible"] = _lista(p["estado"].get("no_disponible"), "perfil.estado.no_disponible")
        if not e["disponible"]:
            raise FuenteInvalida("perfil.estado.disponible", "indique qué textos significan «disponible»")
        out["estado"] = e
    for k in ("libres", "hora", "ubicacion"):
        if p.get(k) is not None:
            out[k] = _regla(p[k], f"perfil.{k}")
    ub = p.get("ubicaciones")
    if out.get("ubicacion"):
        if not isinstance(ub, dict) or not ub or len(ub) > 100:
            raise FuenteInvalida("perfil.ubicaciones", "con regla de ubicación hace falta la tabla texto -> sucursal")
        for texto, suc in ub.items():
            _texto(texto, "perfil.ubicaciones", 120)
            if not isinstance(suc, str) or not _SUCURSAL.match(suc):
                raise FuenteInvalida("perfil.ubicaciones", f"«{suc}» no es un código de sucursal")
        out["ubicaciones"] = dict(ub)
    elif ub:
        raise FuenteInvalida("perfil.ubicaciones", "hay tabla de ubicaciones pero no regla de ubicación")
    elif not sucursal_fija:
        raise FuenteInvalida("sucursal", "sin regla de ubicación, la fuente necesita una sucursal fija")
    out["ignorar"] = _lista(p.get("ignorar"), "perfil.ignorar")
    est = p.get("estabilidad_ms", 800)
    if not isinstance(est, int) or not 0 <= est <= 60_000:
        raise FuenteInvalida("perfil.estabilidad_ms", "entre 0 y 60000")
    out["estabilidad_ms"] = est
    if p.get("sesion_perdida"):
        out["sesion_perdida"] = _texto(p["sesion_perdida"], "perfil.sesion_perdida")
    # E15 · horas que dependen del día elegido, en otra zona de la página
    if p.get("horario") is not None:
        h = p["horario"]
        if not isinstance(h, dict) or set(h) - {"zona", "elemento", "hora", "seleccionado", "recorrer", "ejemplos"}:
            raise FuenteInvalida("perfil.horario", "claves: zona, elemento, hora, seleccionado, recorrer")
        rec = h.get("recorrer", 0)
        if not isinstance(rec, int) or not 0 <= rec <= 10:
            raise FuenteInvalida("perfil.horario.recorrer", "entre 0 y 10 días (solo en la vista previa)")
        out["horario"] = {"zona": _texto(h.get("zona"), "perfil.horario.zona"),
                          "elemento": _texto(h.get("elemento"), "perfil.horario.elemento"),
                          "seleccionado": _texto(h.get("seleccionado"), "perfil.horario.seleccionado", obligatorio=False),
                          "recorrer": rec}
        if h.get("hora") is not None:
            out["horario"]["hora"] = _regla(h["hora"], "perfil.horario.hora")
        if not out["horario"]["seleccionado"]:
            raise FuenteInvalida("perfil.horario.seleccionado", "falta cómo se reconoce el día elegido (p. ej. .selected)")
    # E16 · disponibilidad COMPROBADA por la API oficial de solo lectura del sitio (si existe): GET al MISMO sitio
    if p.get("disponibilidad_api") is not None:
        out["disponibilidad_api"] = validar_api(p["disponibilidad_api"])
    # E15 · zona horaria en la que la página escribe las horas: IANA o «@selector» de un control de la página
    if p.get("zona_horaria"):
        z = _texto(p["zona_horaria"], "perfil.zona_horaria", 120)
        if not z.startswith("@"):
            from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
            try:
                ZoneInfo(z)
            except (ZoneInfoNotFoundError, ValueError):
                raise FuenteInvalida("perfil.zona_horaria", f"zona horaria desconocida: {z}") from None
        out["zona_horaria"] = z
    return out


_RUTA_API = re.compile(r"^/[A-Za-z0-9_./-]{1,200}$")
_PARAM = re.compile(r"^[A-Za-z][A-Za-z0-9_\[\].-]{0,40}$")


def validar_api(a) -> dict:
    """E16 · `disponibilidad_api`: la API OFICIAL de solo lectura que dice qué horas quedan libres en una fecha.
      url              ruta del MISMO sitio que la página observada (/…), sin dominio ni consulta
      parametro_fecha  nombre del parámetro con la fecha (AAAA-MM-DD)
      parametros       otros parámetros fijos de la consulta (servicio, prestador…)
      horas            ruta dentro de la respuesta JSON hasta la lista de horas (vacía: la respuesta ES la lista)
    Solo GET, con la credencial de lectura guardada en Monitor (nunca en el perfil). Un día cuyas horas confirma la API
    es disponibilidad COMPROBADA; sin API (o sin credencial), el aspecto del calendario es solo APARENTE."""
    if not isinstance(a, dict) or set(a) - {"url", "parametro_fecha", "parametros", "horas"}:
        raise FuenteInvalida("perfil.disponibilidad_api", "claves: url, parametro_fecha, parametros, horas")
    url = _texto(a.get("url"), "perfil.disponibilidad_api.url")
    if not _RUTA_API.match(url):
        raise FuenteInvalida("perfil.disponibilidad_api.url", "una ruta del mismo sitio (/…), sin dominio ni consulta")
    pf = _texto(a.get("parametro_fecha"), "perfil.disponibilidad_api.parametro_fecha", 40)
    if not _PARAM.match(pf):
        raise FuenteInvalida("perfil.disponibilidad_api.parametro_fecha", "nombre de parámetro no válido")
    ps = a.get("parametros") or {}
    if not isinstance(ps, dict) or len(ps) > 10 or not all(
            isinstance(k, str) and _PARAM.match(k) and isinstance(v, (str, int)) and len(str(v)) <= 80 for k, v in ps.items()):
        raise FuenteInvalida("perfil.disponibilidad_api.parametros", "hasta 10 parámetros nombre → valor corto")
    horas = a.get("horas") or ""
    if horas and not re.fullmatch(r"[A-Za-z0-9_]{1,40}(\.[A-Za-z0-9_]{1,40}){0,4}", horas):
        raise FuenteInvalida("perfil.disponibilidad_api.horas", "ruta en la respuesta (p. ej. data.horas)")
    return {"url": url, "parametro_fecha": pf, "parametros": {k: str(v) for k, v in ps.items()}, "horas": horas}


def _ruta_credencial(nombre: str) -> Path:
    from ..config import settings
    if not _NOMBRE.match(nombre or ""):
        raise FuenteInvalida("nombre", "nombre de fuente no válido")
    d = Path(settings.data_dir) / "credenciales_lectura"
    d.mkdir(parents=True, exist_ok=True)
    return d / f"{nombre}.json"


def guardar_credencial(nombre: str, token: str) -> None:
    """E16 · credencial de LECTURA de la API del sitio, para una fuente. Se guarda en la carpeta de datos de Monitor
    (no en el perfil ni en la base); el observador la recibe por su entorno y solo hace GET."""
    t = (token or "").strip()
    if not t or len(t) > 512 or any(c in t for c in "\r\n\0 "):
        raise FuenteInvalida("token", "credencial no válida")
    p = _ruta_credencial(nombre)
    p.write_text(json.dumps({"bearer": t}), "utf-8")
    try:
        os.chmod(p, 0o600)
    except OSError:
        pass


def hay_credencial(nombre: str) -> bool:
    try:
        return _ruta_credencial(nombre).exists()
    except FuenteInvalida:
        return False


def entorno_api(nombre: str, perfil: dict | None) -> dict:
    """Variables para el observador: la credencial de lectura solo si el perfil declara la API."""
    if not (perfil or {}).get("disponibilidad_api"):
        return {}
    try:
        t = json.loads(_ruta_credencial(nombre).read_text("utf-8")).get("bearer")
    except (OSError, ValueError, FuenteInvalida):
        return {}
    return {"CAUCE_OBS_API_TOKEN": t} if t else {}


def zona_operacion() -> str | None:
    """Zona IANA en la que opera Monitor (MONITOREO_ZONA_HORARIA); None = la del equipo (la decide el navegador)."""
    from ..captura import zona
    n = zona.nombre()
    return None if n == "local" else n


def _hosts_permitidos(env=None) -> set[str]:
    e = env if env is not None else os.environ
    raw = e.get(VARIABLE_HOSTS, "")
    from ..autorrelleno import puesto_seguro as ps          # E15: los dominios autorizados desde la interfaz (vigentes)
    return {h.strip().lower() for h in raw.split(",") if _HOST.match(h.strip().lower())} | set(ps.dominios(dict(e)))


def _robots_permite(url: str, timeout_s: float = 10.0) -> bool:
    """¿Admite el sitio una lectura automática de esa página? (robots.txt; sin robots.txt, sí). Si no se puede saber, no."""
    import urllib.error
    import urllib.request
    from urllib import robotparser
    u = urlsplit(url)
    base = f"{u.scheme}://{u.netloc}"
    rp = robotparser.RobotFileParser()
    try:
        r = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            urllib.request.Request(base + "/robots.txt", headers={"User-Agent": AGENTE}), timeout=timeout_s)
        rp.parse(r.read(200_000).decode("utf-8", "replace").splitlines())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False                       # el sitio cierra la lectura automática
        rp.parse([])                           # 404 y similares: sin reglas
    except (OSError, ValueError):
        raise FuenteInvalida("url", "no se pudo comprobar si el sitio admite lectura automática (robots.txt)") from None
    return rp.can_fetch(AGENTE, url)


AGENTE = "CauceObservador"


def comprobar_lectura_publica(url: str) -> tuple[bool, str]:
    """E15 · Regla ÚNICA de «página pública» para Monitor y Forms (Forms la pide a través del proxy del puesto):
    https, dominio (no IP) y robots.txt que admita la lectura automática de ESA dirección. Si no se puede saber, no."""
    u = urlsplit(url or "")
    host = (u.hostname or "").lower()
    if u.scheme != "https" or not host or u.username or u.password or host in LOCALES:
        return False, "un sitio externo debe ser https://dominio/…, sin usuario ni contraseña"
    try:
        ok = _robots_permite(url)
    except FuenteInvalida as e:
        return False, e.mensaje
    return (True, "robots.txt admite la lectura automática") if ok else \
        (False, f"{host} no admite lectura automática de esa dirección (robots.txt)")


def validar_url(url, autorizacion=None, hoy: date | None = None, produccion: bool | None = None, env=None,
                solo_lectura: bool = False) -> dict | None:
    """Reglas de acceso de una página. Local (127.0.0.1): solo laboratorio. Externa: https, y
    - para OBSERVAR u operar, su dominio registrado por un administrador («Estado de Cauce → Dominios autorizados» o
      MONITOREO_OBSERVADOR_HOSTS al instalar);
    - para ANALIZARLA o verla una vez (solo lectura, un GET, sin guardar), basta con que el sitio admita la lectura
      automática (robots.txt). Los límites del sitio (CAPTCHA, inicio de sesión, 401/403/429) detienen igual.
    `autorizacion` se conserva por compatibilidad: ya no se exige ningún documento dentro del programa."""
    _texto(url, "url", 300)
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    if u.scheme not in ("http", "https") or not host or u.username or u.password:
        raise FuenteInvalida("url", "debe ser http(s)://host/ruta, sin usuario ni contraseña")
    if produccion is None:
        from .. import entorno
        produccion = entorno.is_production()
    if host in LOCALES:
        if produccion:
            raise FuenteInvalida("url", "una fuente local (laboratorio) no se usa en producción")
        return None
    if u.scheme != "https":
        raise FuenteInvalida("url", "un sitio que no es local debe usar https")
    if host in _hosts_permitidos(env):
        return {"host": host, "registrado": True}
    if solo_lectura:
        if not _robots_permite(url):
            raise FuenteInvalida("url", f"{host} no admite lectura automática de esa página (robots.txt): no se analiza")
        return {"host": host, "registrado": False, "solo_lectura": True}
    raise FuenteInvalida("url", f"el dominio {host} no está registrado: regístrelo en «Estado de Cauce → Dominios "
                                f"autorizados» (o en {VARIABLE_HOSTS}, al instalar) para observarlo u operar con él")


def validar(d: dict, hoy: date | None = None, produccion: bool | None = None, env=None, solo_lectura: bool = False) -> dict:
    nombre = d.get("nombre")
    if not isinstance(nombre, str) or not _NOMBRE.match(nombre):
        raise FuenteInvalida("nombre", "minúsculas, números, - y _ (2 a 41)")
    tramite = d.get("tramite")
    if not isinstance(tramite, str) or not _TRAMITE.match(tramite):
        raise FuenteInvalida("tramite", "código de trámite de Cauce (p. ej. alta)")
    suc = d.get("sucursal") or None
    if suc is not None and not (isinstance(suc, str) and _SUCURSAL.match(suc)):
        raise FuenteInvalida("sucursal", "código de sucursal")
    estrategia = d.get("estrategia", "dom")
    if estrategia not in ("dom", "visual", "ambas"):
        raise FuenteInvalida("estrategia", "dom, visual o ambas")
    iv = d.get("intervalo_visual_ms", 1000)
    if not isinstance(iv, int) or not 250 <= iv <= 60_000:
        raise FuenteInvalida("intervalo_visual_ms", "entre 250 y 60000")
    perfil = validar_perfil(d.get("perfil"), suc)
    aut = validar_url(d.get("url"), d.get("autorizacion"), hoy, produccion, env, solo_lectura=solo_lectura)
    return {"nombre": nombre, "url": d["url"], "tramite": tramite, "sucursal": suc, "estrategia": estrategia,
            "intervalo_visual_ms": iv, "perfil": perfil, "autorizacion": aut}


def sucursales_de(c) -> set[str]:
    """Sucursales que esta fuente puede reportar (la python vuelve a comprobar lo que emite el navegador)."""
    p = c.perfil or {}
    out = set((p.get("ubicaciones") or {}).values())
    if c.sucursal and c.sucursal != "*":
        out.add(c.sucursal)
    return out


# ---------------------------------------------------------------- persistencia
def configurar(db, d: dict, usuario: str, now: datetime) -> dict:
    from ..models import ObservadorConfig
    from .observador import ACTIVO
    v = validar(d)
    k = clave(v["nombre"])
    with db.session() as s:
        c = s.get(ObservadorConfig, k)
        if c is not None and c.activo:
            return {**vista(c), "ya_existia": True}
        if c is None:
            c = ObservadorConfig(clave=k, created_at=now, creado_por=usuario[:64])
            s.add(c)
        c.sucursal, c.tramite, c.mes = v["sucursal"] or "*", v["tramite"], None
        c.estrategia, c.intervalo_visual_ms = v["estrategia"], v["intervalo_visual_ms"]
        c.url, c.perfil, c.autorizacion = v["url"], v["perfil"], v["autorizacion"]
        c.activo, c.estado, c.motivo, c.reinicios, c.updated_at = True, ACTIVO, "", 0, now
        s.flush()
        return {**vista(c), "ya_existia": False}


def vista(c) -> dict:
    from .observador import vista_config
    return {**vista_config(c), "nombre": c.clave[len(PREFIJO):], "url": c.url, "perfil": c.perfil,
            "autorizacion": c.autorizacion}


def listar(db) -> list[dict]:
    from ..models import ObservadorConfig
    with db.session() as s:
        return [vista(c) for c in s.scalars(select(ObservadorConfig).where(ObservadorConfig.clave.like(PREFIJO + "%"))
                                             .order_by(ObservadorConfig.clave))]


# ---------------------------------------------------------------- vista previa (una sola lectura, sin guardar nada)
def probar(d: dict, timeout_s: float = 40.0) -> dict:
    """Abre la página UNA vez, aplica el perfil y devuelve lo que reconocería (días por sucursal, no reconocidos,
    controles detectados). No registra nada ni lanza coincidencias: sirve para que una persona valide el perfil."""
    v = validar(d, solo_lectura=True)          # vista previa: una lectura, sin guardar (página pública que lo admita)
    if shutil.which("node") is None:
        raise RuntimeError("Node.js no está disponible: el observador necesita Node + Playwright")
    cfg = {"url": v["url"], "perfil": v["perfil"], "sucursal": v["sucursal"], "estrategia": "dom", "una_vez": True,
           "zona_operacion": zona_operacion()}
    fd, ruta = tempfile.mkstemp(prefix="fuente-web-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    try:
        p = subprocess.run(["node", str(SCRIPT_WEB), ruta], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout_s,
                           env={**navegador.entorno(), **entorno_api(v["nombre"], v["perfil"])})
    finally:
        os.unlink(ruta)
    lineas = [json.loads(x[4:]) for x in p.stdout.splitlines() if x.startswith("OBS ")]
    ini = next((x for x in lineas if x.get("tipo") == "INICIAL"), None)
    vistas = [x for x in lineas if x.get("tipo") == "VISTA"]
    errores = [x.get("mensaje") for x in lineas if x.get("tipo") == "ERROR"]
    return {"fuente": v["nombre"], "url": v["url"], "dias": (ini or {}).get("celdas", []),
            "elementos": (ini or {}).get("elementos"), "no_reconocidos": (ini or {}).get("no_reconocidos", []),
            "muestras_no_reconocidas": (ini or {}).get("muestras", []), "encontrados": (ini or {}).get("encontrados"),
            "horas_del_dia": (ini or {}).get("horas_del_dia"), "zona_horaria": (ini or {}).get("zona_horaria"),
            "recorridos": (ini or {}).get("recorridos") or [],
            # E16: cómo se supo la disponibilidad (api = comprobada por la API oficial; aparente = solo el calendario)
            "disponibilidad": (ini or {}).get("disponibilidad"),
            "vista": vistas[-1] if vistas else None, "errores": errores[:3]}


# ---------------------------------------------------------------- E15 · asistente: análisis de estructura (solo lectura)
def analizar(url: str, autorizacion=None, timeout_s: float = 45.0) -> dict:
    """Abre la página UNA vez, en solo lectura y con las mismas reglas de acceso que observarla (sitios locales solo en
    laboratorio; los demás, https y un sitio que admita la lectura automática), y propone dónde están las fechas, el
    estado, los lugares, la hora y la ubicación. Ante un control de acceso se detiene. No guarda nada."""
    validar_url(url, autorizacion, solo_lectura=True)
    if shutil.which("node") is None:
        raise RuntimeError("Node.js no está disponible: el analizador necesita Node + Playwright")
    cfg = {"url": url, "analizar": True, "una_vez": True, "estrategia": "dom", "zona_operacion": zona_operacion()}
    fd, ruta = tempfile.mkstemp(prefix="fuente-web-analisis-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    try:
        p = subprocess.run(["node", str(SCRIPT_WEB), ruta], cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout_s, env=navegador.entorno())
    finally:
        os.unlink(ruta)
    lineas = [json.loads(x[4:]) for x in p.stdout.splitlines() if x.startswith("OBS ")]
    an = next((x for x in lineas if x.get("tipo") == "ANALISIS"), None)
    bloq = next((x for x in lineas if x.get("tipo") == "VISTA" and x.get("estado") == "BLOQUEADO_CONTROL"), None)
    errores = [x.get("mensaje") for x in lineas if x.get("tipo") == "ERROR"]
    if bloq:
        return {"estado": "BLOQUEADO", "motivo": bloq.get("detalle") or "la página pide un control de acceso", "candidatos": []}
    if an is None:
        return {"estado": "ERROR", "motivo": "; ".join(e for e in errores if e)[:300] or "no se pudo leer la página", "candidatos": []}
    cands = an.get("candidatos") or []
    if not cands:
        return {"estado": "SIN_ESTRUCTURA", "motivo": "No se encontraron elementos repetidos con fechas: esta página no se "
                "puede configurar con el asistente.", "candidatos": [], "fechas_vistas": an.get("fechas_vistas")}
    return {"estado": "AMBIGUO" if an.get("ambiguo") else "PROPUESTA", "candidatos": cands,
            "motivo": "Hay más de una estructura igual de plausible: elija cuál es la de los turnos." if an.get("ambiguo") else None}
