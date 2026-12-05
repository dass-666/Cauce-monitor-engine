"""Aplicación FastAPI: API + panel web + motor en segundo plano."""
from __future__ import annotations

import logging
import os
import secrets
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, text

from . import entorno
from .config import settings
from .db import Database
from .engine.scheduler import Scheduler
from .models import User
from .security import hash_password
from .version import VERSION  # v2.2.1: una sola fuente de la versión (antes "2.0.0-dev" fijo aquí)

log = logging.getLogger("monitoreo")


class SinConsulta(logging.Filter):
    """E14 (revisión de seguridad, hallazgo 10): el registro de accesos guarda la ruta SIN la parte de consulta.
    Las búsquedas (`/api/requests?q=<nombre del titular>`) y cualquier otro parámetro podían acabar en
    data/logs/monitoreo.log con datos de personas. Solo se toca el registro: la petición llega entera a la API."""

    def filter(self, record: logging.LogRecord) -> bool:
        a = record.args
        if isinstance(a, tuple) and len(a) >= 3 and isinstance(a[2], str) and "?" in a[2]:
            record.args = (*a[:2], a[2].split("?", 1)[0] + "?…", *a[3:])
        return True


def proteger_registro_de_accesos() -> None:
    lg = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, SinConsulta) for f in lg.filters):
        lg.addFilter(SinConsulta())
WEB_DIR = Path(__file__).parent / "web"


BOOTSTRAP_LOCK_ID = 727275  # candado consultivo de PostgreSQL para la siembra inicial


@contextmanager
def _bootstrap_lock(db: Database):
    """v1.2: dos instancias que arrancan a la vez sobre una base vacía sembraban en paralelo.
    En PostgreSQL la segunda se caía (admin o región duplicados) o podía duplicar canales
    (avisos dobles). Se serializa con un candado consultivo. SQLite ya serializa cada
    transacción con BEGIN IMMEDIATE y cada paso de siembra comprueba e inserta en la misma."""
    if db.is_sqlite:
        yield
        return
    with db.engine.connect() as c:
        c.execute(text("SELECT pg_advisory_lock(:k)"), {"k": BOOTSTRAP_LOCK_ID})
        c.commit()
        try:
            yield
        finally:
            c.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": BOOTSTRAP_LOCK_ID})
            c.commit()


def bootstrap(db: Database, seed_demo: bool, production: bool = False) -> str | None:
    """Crea tablas, datos base y el administrador inicial. Devuelve la contraseña generada si la hubo."""
    report = db.migrate(make_backup=True)  # respaldo automático si cambia el esquema de una base con datos
    if report.steps:
        log.warning("Migración de esquema: %s", "; ".join(report.steps))
    with _bootstrap_lock(db):
        return _seed_and_admin(db, seed_demo, production)


def _seed_and_admin(db: Database, seed_demo: bool, production: bool) -> str | None:
    from .simulator.seed import seed_base, seed_demo as do_seed_demo
    seed_base(db, production=production)
    if seed_demo and not production:  # en producción nunca se crean datos de demostración
        import os
        do_seed_demo(db, port=int(os.environ.get("MONITOREO_PUERTO", "8000")))
        from .simulator.seed import seed_captura
        seed_captura(db)        # v1.5: también al actualizar una base de demostración anterior
    generated = None
    with db.session() as s:
        if not s.scalar(select(User.id).where(User.role == "admin").limit(1)):
            pwd = settings.admin_password
            if not pwd:
                if production:
                    raise entorno.ConfigError([
                        "No existe ningún administrador y falta MONITOREO_ADMIN_PASSWORD. En producción no se "
                        "genera una contraseña automática: defínela en .env (mín. 12 caracteres)."])
                pwd = generated = secrets.token_urlsafe(12)
            s.add(User(username=settings.admin_user, password_hash=hash_password(pwd), role="admin"))
    # v1.1: la recuperación (entregas a medias, simulaciones interrumpidas...) la ejecuta el
    # planificador cuando obtiene el liderazgo, para no interferir con otra instancia activa.
    return generated


def create_app(db_url: str | None = None, start_engine: bool | None = None, seed_demo: bool | None = None) -> FastAPI:
    review = entorno.enforce()  # en producción, una configuración insegura impide arrancar (ConfigError)
    production = review.entorno == entorno.PRODUCCION
    for w in review.avisos:
        log.warning("Configuración: %s", w)
    db = Database(db_url or settings.db_url)
    start = settings.start_engine if start_engine is None else start_engine
    seed = settings.seed_demo if seed_demo is None else seed_demo

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        proteger_registro_de_accesos()      # después de que uvicorn configure sus registros
        try:
            generated = bootstrap(db, seed, production=production)
        except entorno.ConfigError as e:
            import sys
            print("\nEL SERVIDOR NO ARRANCA:\n" + "\n".join("  - " + p for p in e.problems) + "\n",
                  file=sys.stderr, flush=True)
            raise
        if generated:
            msg = (f"\n{'=' * 64}\n  Usuario administrador creado: '{settings.admin_user}'\n"
                   f"  Contraseña generada (cámbiala en el panel): {generated}\n"
                   f"  Para fijarla tú, define MONITOREO_ADMIN_PASSWORD en .env\n{'=' * 64}\n")
            print(msg, flush=True)
            (settings.data_dir / "CREDENCIAL_INICIAL.txt").write_text(
                msg + "\nBorra este archivo después de iniciar sesión.\n", encoding="utf-8")
        # v2.4: recuperación segura. Antes de arrancar nada: si se restauró un respaldo o el diario de eventos
        # críticos no cuadra con la base, las operaciones con el portal quedan bloqueadas (y se dice por qué).
        from . import recuperacion
        try:
            recuperacion.preparar(db)
        except Exception:  # noqa: BLE001 - la puerta de cada operación vuelve a evaluar y falla cerrada
            log.exception("recuperación: la comprobación de arranque falló")
        # Laboratorio aislado: un Monitor que murió de golpe pudo dejar procesos de la cuenta del conector (en Linux
        # no hay Job Object). Se terminan al arrancar; sin la variable no se importa nada del autorrellenado.
        if os.environ.get("MONITOREO_AUTORRELLENO_AISLAMIENTO"):
            try:
                from .autorrelleno import adaptador as _ad
                _ad.al_arrancar()
            except Exception:  # noqa: BLE001 - la comprobación de cada lanzamiento vuelve a hacerlo y falla cerrada
                log.exception("autorrelleno: limpieza de procesos de la cuenta del conector al arrancar falló")
        if (os.environ.get("MONITOREO_PUESTO_SEGURO") or "").strip() == "1":   # E14: puesto Forms aislado
            try:
                from .autorrelleno import puesto_seguro as _ps
                _ps.al_arrancar()
            except Exception:  # noqa: BLE001 - el arranque del puesto vuelve a comprobarlo y falla cerrado
                log.exception("puesto aislado: limpieza de procesos de la cuenta del conector al arrancar falló")
        # Laboratorio de autorrellenado: un autorrellenado que estaba abierto cuando Monitor murió de golpe se cierra en
        # su historial como INTERRUMPIDO (y su operación exige motivo para volver a abrir el formulario).
        if (os.environ.get("MONITOREO_AUTORRELLENO_LAB") or "").strip().lower() in ("1", "true", "si", "sí", "yes"):
            try:
                from .autorrelleno import adaptador as _ad
                _ad.recuperar_interrumpidas(db)
            except Exception:  # noqa: BLE001
                log.exception("autorrelleno: no se pudo cerrar el historial de autorrellenados interrumpidos")
        # Network Engine (solo lectura): única fuente del estado de red que muestra Monitor. Sin configuración no se
        # importa nada ni se arranca ningún hilo; con configuración, un hilo propio consulta y /api/red lee su copia.
        if os.environ.get("MONITOREO_NETWORK_TOKEN_FILE"):
            try:
                from .red_lectura import servicio as _red
                app.state.red, app.state.red_razon = _red.desde_entorno()
                if app.state.red is not None:
                    app.state.red.iniciar()
            except Exception:  # noqa: BLE001 - Monitor arranca igual sin la lectura de red
                log.exception("red: no se pudo iniciar la lectura de Network Engine")
                app.state.red, app.state.red_razon = None, "error_al_iniciar"
        # E25: el destino del portal se confirma ANTES de activar el planificador y los observadores (nunca contactar por
        # accidente el portal de otra instancia, p. ej. el de E14, desde una instancia de desarrollo).
        from . import destino_portal
        app.state.destino_portal = destino_portal.revisar()
        if not app.state.destino_portal["permitido"]:
            log.warning("Planificador y observadores NO activados: %s", app.state.destino_portal["explicacion"])
        if start and app.state.destino_portal["permitido"]:
            app.state.scheduler = Scheduler(db)
            app.state.scheduler.start()
        if app.state.modulos["flujo_admin"] and app.state.destino_portal["permitido"]:   # v2.1: restaura los observadores
            from .planificador.observador import Supervisor
            app.state.supervisor = Supervisor(db)
            app.state.supervisor.start()
        yield
        if app.state.red is not None:
            app.state.red.detener()
        import sys as _sys
        if "monitoreo.autorrelleno.puesto_seguro" in _sys.modules:   # E14: cierra Forms aislado, revoca y para el proxy
            _sys.modules["monitoreo.autorrelleno.puesto_seguro"].apagar()
        if "monitoreo.autorrelleno.adaptador" in _sys.modules:   # solo laboratorio: no deja Forms abierto al parar
            _sys.modules["monitoreo.autorrelleno.adaptador"].apagar()
        if app.state.supervisor is not None:
            app.state.supervisor.stop()
        if start and app.state.scheduler:
            await app.state.scheduler.stop()
        db.engine.dispose()

    app = FastAPI(title="Motor de Monitoreo de Disponibilidad", version=VERSION, lifespan=lifespan,
                  docs_url=None if production else "/api/docs", redoc_url=None,
                  openapi_url=None if production else "/api/openapi.json")
    app.state.db = db
    app.state.scheduler = None
    app.state.supervisor = None
    app.state.destino_portal = None
    app.state.red = None
    app.state.red_razon = "no_configurado"
    app.state.entorno = review
    from .api.ratelimit import ApiRateLimiter, middleware as rate_middleware
    app.state.api_limiter = ApiRateLimiter()
    app.middleware("http")(rate_middleware(app.state.api_limiter))

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if not request.url.path.startswith("/api/docs"):
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    from sqlalchemy.exc import DBAPIError, InvalidatePoolError

    @app.exception_handler(DBAPIError)
    @app.exception_handler(InvalidatePoolError)
    async def bd_no_disponible(request: Request, exc: Exception):
        # v2.0 (resistencia): si la base de datos no responde, contestar 503 explícito en lugar de cortar
        # la conexión o devolver un 500 genérico. Nada se dio por hecho: el cliente debe reintentar.
        # Una sola línea en el registro (sin traza ni parámetros SQL, que podrían llevar datos).
        log.warning("base de datos no disponible en %s: %s", request.url.path, type(getattr(exc, "orig", exc)).__name__)
        return JSONResponse({"detail": "Base de datos no disponible; no se guardó ningún cambio. Reintenta en unos segundos.",
                             "codigo": "BD_NO_DISPONIBLE"}, status_code=503, headers={"Retry-After": "5"})

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        # Nunca devolver trazas internas al cliente (pueden revelar rutas o datos).
        log.exception("error no controlado en %s", request.url.path)
        return JSONResponse({"detail": "Error interno"}, status_code=500)

    from .api.routes import router
    from .api.observability import router as obs_router
    from .api.centro import router as centro_router
    app.include_router(router)
    app.include_router(obs_router)
    app.include_router(centro_router)
    from .api.recuperacion import router as recuperacion_router     # v2.4: recuperación segura (administrador)
    app.include_router(recuperacion_router)
    from .api.red import router as red_router            # estado de red según Network Engine (solo lectura, todos los roles)
    app.include_router(red_router)
    from .api.forms_puesto import router as forms_puesto_router   # E12: expediente → puesto Forms (solo laboratorio)
    app.include_router(forms_puesto_router)
    from .api.cauce import router as cauce_router                 # E14: «Estado de Cauce», los tres motores en una pantalla
    app.include_router(cauce_router)
    from .api.jornada import router as jornada_router             # E15: panel «Jornada» (iniciar, pausar, finalizar)
    app.include_router(jornada_router)
    from .api.validaciones import router as validaciones_router   # E25: asistente de validaciones físicas A–G (lab)
    app.include_router(validaciones_router)
    # Flujo administrativo (captura, consentimiento, ventanilla, plan, mesa de control): siempre fuera de
    # producción; en producción solo con MONITOREO_PRODUCCION_FLUJO_ADMIN=1 (desactivado por omisión).
    # Laboratorio, portal de prueba, emuladores y rutas de prueba: NUNCA en producción. Ver monitoreo/modulos.py.
    from . import modulos
    app.state.modulos = modulos.montar(app, production)
    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html")

    return app
