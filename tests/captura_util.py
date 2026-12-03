"""Utilidades de las pruebas v1.5 (portal de prueba como proceso + motor sin planificador)."""
from __future__ import annotations

import itertools
import random

from fastapi.testclient import TestClient

from monitoreo.app import create_app
from monitoreo.captura import seguimiento
from monitoreo.engine.clock import RealClock
from monitoreo.engine.pipeline import RuntimeState, maintenance, poll_source, process_pending_events
from monitoreo.models import Source

ADMIN_PWD = "Admin-Prueba-123"
OP_PWD = "Operador-123"
_n = itertools.count(1)


def letras(n: int) -> str:
    out = ""
    while True:
        n, r = divmod(n, 26)
        out = chr(65 + r) + out
        if n == 0:
            return out.capitalize()


def siguiente_registro() -> int:
    return next(_n)


def elegir_registro(tramites_en_orden, libres_por_tramite, minimo=4):
    """Primer índice cuyo trámite tiene al menos `minimo` unidades libres; None si ninguno.

    Función pura (sin portal ni base de datos): la prueba determinista de la selección usa solo esto."""
    buenos = {t for t, v in libres_por_tramite.items() if v >= minimo}
    for i, t in enumerate(tramites_en_orden):
        if t in buenos:
            return i
    return None


class Lab:
    """Motor (API + ciclo manual) apuntando a un portal de prueba que corre en otro proceso."""

    def __init__(self, url: str, portal, operadores=("op1", "op2"), regiones=("NORTE",)):
        self.portal = portal
        self.c = TestClient(create_app(url, start_engine=False, seed_demo=False))
        self.c.__enter__()
        self.db = self.c.app.state.db
        self.h = self.login("admin", ADMIN_PWD)
        self.clock, self.runtime, self.rng = RealClock(), RuntimeState(), random.Random(3)
        # Laboratorio de la v1.5: modalidad POR_HORARIO explícita (la v1.6 usa POR_DIA por defecto)
        from monitoreo.engine.params import set_params
        with self.db.session() as s:
            set_params(s, {"captura_modo": "POR_HORARIO"})
        self.ops = {}
        for u in operadores:
            r = self.c.post("/api/users", headers=self.h, json={"username": u, "password": OP_PWD, "role": "operador",
                                                                 "regions": list(regiones), "operator_name": f"Operador {u}"})
            assert r.status_code == 201, r.text
            self.ops[u] = self.login(u, OP_PWD)
        with self.db.session() as s:
            src = Source(code="portal-lab", name="Portal de reservaciones de prueba", region="CENTRO",
                         availability_type="calendario", connector_type="portal_reservas",
                         config={"url_base": portal.base, "token_env": "MONITOREO_PORTAL_TOKEN", "timeout_s": 5},
                         interval_s=1, jitter_pct=0, rate_limit_per_min=600)
            s.add(src)
            s.flush()
            self.source_id = src.id

    def cerrar(self):
        self.c.__exit__(None, None, None)

    def login(self, u, p):
        r = self.c.post("/api/auth/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    def ciclo(self):
        """Una vuelta del motor: consultar el portal, procesar eventos, mantenimiento y seguimiento."""
        with self.db.session() as s:
            s.get(Source, self.source_id).next_poll_at = None
        poll_source(self.db, self.source_id, self.clock, self.runtime, self.rng)
        process_pending_events(self.db, self.clock)
        maintenance(self.db, self.clock)
        return seguimiento.mantenimiento(self.db, self.clock.now())

    def datos_expediente(self, n: int | None = None, region="NORTE", **kw):
        n = n or siguiente_registro()
        reg = self.portal.registro(n)
        d = {"nombre": f"Persona Ficticia {letras(n)}", "fecha_nacimiento": reg["fecha_nacimiento"],
             "telefono": f"555{n:07d}", "telefono_confirmacion": f"555{n:07d}",
             "correo": f"persona{n}@ejemplo.test", "correo_confirmacion": f"persona{n}@ejemplo.test",
             "region": region, "tipo_tramite": reg["tramite"], "id_registro_previo": reg["identificador"]}
        d.update(kw)
        return d

    def crear(self, h=None, **kw):
        r = self.c.post("/api/expedientes", headers=h or self.h, json=self.datos_expediente(**kw))
        assert r.status_code == 201, r.text
        return r.json()

    def operador_de(self, eid) -> str:
        with self.db.session() as s:
            from monitoreo.models import Expediente, Operator, User
            e = s.get(Expediente, eid)
            op = s.get(Operator, e.operator_id)
            return s.get(User, op.user_id).username

    def hasta_confirmar(self, eid, h):
        """Recorrido del operador: preparar -> revisar -> enviar -> calendario -> horario -> confirmar."""
        r = self.c.post(f"/api/expedientes/{eid}/preparar", headers=h)
        assert r.status_code == 200, r.text
        rid = r.json()["reservacion"]["id"]
        r = self.c.post(f"/api/reservaciones/{rid}/enviar-datos", headers=h, json={"revisado": True})
        assert r.status_code == 200, r.text
        hs = r.json()["calendario"]["horarios"]
        assert hs, "el calendario debería tener horarios libres"
        r = self.c.post(f"/api/reservaciones/{rid}/seleccionar", headers=h, json={"horario": hs[0]["id"]})
        assert r.status_code == 200, r.text
        return rid, hs


    def registro_con_cupo(self, region: str = "NORTE", minimo: int = 4) -> int:
        """Número de registro cuyo trámite tiene cupo en `region` según lo último que vio el motor.

        El portal de laboratorio siembra sus registros y su disponibilidad con la fecha de hoy y un generador
        cuyo orden de consumo cambia con el día de la semana: el trámite de un registro (y los cupos de cada
        trámite) NO son fijos. Una prueba que necesita dos asignaciones no puede suponer que un trámite
        cualquiera tenga cupo para dos; aquí se elige uno que sí lo tenga, sin tocar el portal."""
        from sqlalchemy import select
        from monitoreo.models import SlotState
        self.ciclo()
        with self.db.session() as s:
            libres: dict[str, int] = {}
            for x in s.scalars(select(SlotState).where(SlotState.region == region)):
                t = (x.attributes or {}).get("tramite")
                libres[t] = libres.get(t, 0) + max(0, (x.available or 0) - (x.held or 0))
        n0 = siguiente_registro()
        orden = [self.portal.registro(n0 + k)["tramite"] for k in range(30)]
        i = elegir_registro(orden, libres, minimo)
        assert i is not None, f"ningún trámite de {region} tiene {minimo} unidades libres: {libres}"
        for _ in range(i):
            siguiente_registro()
        return n0 + i


MANUALES = {"clave_identidad": "QXZ482915", "acepto_privacidad": "si"}   # ficticios; nunca deben guardarse


class LabDia(Lab):
    """v1.6: el mismo laboratorio, en modalidad POR_DIA (conector `portal_dias`, contrato por día)."""

    def __init__(self, url: str, portal, operadores=("op1", "op2"), regiones=("NORTE",), mecanismo="periodico"):
        super().__init__(url, portal, operadores, regiones)
        from monitoreo.engine.params import set_params
        with self.db.session() as s:
            set_params(s, {"captura_modo": "POR_DIA"})
            src = s.get(Source, self.source_id)
            src.connector_type, src.code = "portal_dias", "portal-lab-dias"
            src.config = {"url_base": portal.base, "token_env": "MONITOREO_PORTAL_TOKEN", "timeout_s": 5,
                          "mecanismo": mecanismo}

    def datos_expediente(self, n: int | None = None, region="NORTE", **kw):
        kw.setdefault("sucursal", "NOR-1")
        kw.setdefault("sucursales_alternativas", ["NOR-2"])
        return super().datos_expediente(n, region, **kw)

    def hasta_fecha(self, eid, h, manuales=None, sucursal=None, elegir=None):
        """preparar -> enviar datos (con lo que teclea el operador) -> elegir un día DISPONIBLE."""
        r = self.c.post(f"/api/expedientes/{eid}/preparar", headers=h)
        assert r.status_code == 200, r.text
        rid = r.json()["reservacion"]["id"]
        body = {"revisado": True, "manuales": dict(manuales or MANUALES)}
        if sucursal:
            body["sucursal"] = sucursal
        r = self.c.post(f"/api/reservaciones/{rid}/enviar-datos", headers=h, json=body)
        assert r.status_code == 200, r.text
        cal = r.json()["calendario"]
        libres = [d for d in cal["dias"] if d["estado"] == "DISPONIBLE"]
        # v1.7: el calendario muestra un MES. Cerca de fin de mes (o con los días del mes ya ocupados por
        # pruebas anteriores) los libres están en el mes siguiente: el operador pulsa «Mes siguiente».
        # Antes esta ayuda daba por hecho que el mes en curso siempre tenía días: fallaba según la fecha.
        mes = cal.get("mes")
        for _ in range(2):
            if libres or not mes:
                break
            y, m = (int(x) for x in mes.split("-"))
            mes = f"{y + m // 12:04d}-{m % 12 + 1:02d}"
            r = self.c.get(f"/api/reservaciones/{rid}/calendario", headers=h,
                           params={"mes": mes, **({"sucursal": cal["sucursal"]} if cal.get("sucursal") else {})})
            assert r.status_code == 200, r.text
            cal = r.json()["calendario"] if "calendario" in r.json() else r.json()
            libres = [d for d in cal["dias"] if d["estado"] == "DISPONIBLE"]
        assert libres, ("el calendario debería tener días disponibles", cal.get("mes"))
        dia = elegir(libres) if elegir else libres[0]
        r = self.c.post(f"/api/reservaciones/{rid}/seleccionar-dia", headers=h,
                        json={"fecha": dia["fecha"], "sucursal": cal["sucursal"]})
        assert r.status_code == 200, r.text
        return rid, {**dia, "sucursal": cal["sucursal"]}
