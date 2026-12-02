"""E17b · Integración del puesto Forms AISLADO con Network Engine (ver puesto_seguro.py y puesto_forms.enviar).

1. **Credencial propia y temporal del puesto.** Monitor tiene una credencial ``issuer`` de Network Engine
   (``MONITOREO_NETWORK_EMISOR_TOKEN_FILE``) que SOLO sirve para emitir y revocar credenciales ``session`` de corta vida
   llamadas «puesto-…». Al abrir el puesto se emite una, se deja en la carpeta de trabajo de la cuenta restringida
   (formato que Forms lee, ``CAUCE-PLAIN1``; la cuenta no puede descifrar la DPAPI de Monitor) y se pasa a Forms como
   ``CAUCE_NE_SESSION_TOKEN_FILE``. Con ella Forms solo puede registrar SU sesión y latir (ni admin, ni lectura de la
   red). Al cerrar el puesto se REVOCA y se borra el archivo; caduca sola aunque Monitor muera de golpe, y al volver a
   arrancar Monitor revoca cualquier credencial que él hubiera emitido y siguiera activa.
2. **Red fiable para enviar.** Antes de pulsar «enviar» en un portal que NO es local (depende de internet), Monitor pide a
   Network Engine su estado: solo se envía con mediciones REALES (no simuladas), conectividad utilizable y la red
   estable (ni sin conexión, ni recuperándose). Si Network Engine no responde, tampoco: «sin información» no es «hay
   red». Nada de esto toca a los portales locales (127.0.0.1), que no dependen de internet.
"""
from __future__ import annotations

import ipaddress
import logging
import os
import secrets
import sys
from pathlib import Path
from typing import Mapping, Optional
from urllib.parse import urlsplit

from .lector import ARCHIVO_TOKEN_ENV, DIRECTORIO_ENV, PUERTO_DEFECTO, PUERTO_ENV, _ruta_red

log = logging.getLogger("monitoreo.red_lectura.emisor")

EMISOR_ENV = "MONITOREO_NETWORK_EMISOR_TOKEN_FILE"
ARCHIVO_PUESTO = "ne-session.token"           # el mismo nombre que los respaldos del puesto ya excluyen
MAGIC_PLANO = b"CAUCE-PLAIN1\n"


class SinEmisor(Exception):
    pass


def _puerto(env: Mapping[str, str]) -> int:
    try:
        return int(env.get(PUERTO_ENV, str(PUERTO_DEFECTO)))
    except ValueError:
        return PUERTO_DEFECTO


def _importar(env: Mapping[str, str]):
    ruta = _ruta_red(env)
    if ruta and ruta not in sys.path:
        sys.path.append(ruta)
    import cauce.client as cc                      # import perezoso: Monitor no exige el paquete
    return cc


def cliente_emisor(env: Mapping[str, str]):
    ruta = (env.get(EMISOR_ENV) or "").strip()
    if not ruta:
        raise SinEmisor("no_configurado")
    try:
        cc = _importar(env)
        if not hasattr(cc, "CauceIssuerClient"):
            raise SinEmisor("network_engine_sin_emisor")
        return cc.CauceIssuerClient.from_token_file(ruta, port=_puerto(env))
    except SinEmisor:
        raise
    except Exception as e:  # noqa: BLE001 - ni la ruta ni el texto
        raise SinEmisor("credencial_emisora_ilegible:" + type(e).__name__) from e


def entregar(env: Mapping[str, str], carpeta: Path, horas: int) -> dict:
    """Emite la credencial del puesto y la deja para la cuenta. Devuelve {id, archivo, puerto}. Lanza SinEmisor."""
    c = cliente_emisor(env)
    nombre = "puesto-" + secrets.token_hex(4)
    try:
        r = c.issue(nombre, ttl_s=horas * 3600 + 600)
    except Exception as e:  # noqa: BLE001
        raise SinEmisor("emision_rechazada:" + (getattr(e, "code", None) or type(e).__name__)) from e
    token = r.pop("token", None)
    archivo = Path(carpeta) / ARCHIVO_PUESTO
    try:
        archivo.parent.mkdir(parents=True, exist_ok=True)
        tmp = archivo.with_suffix(".tmp")
        tmp.write_bytes(MAGIC_PLANO + str(token).encode("utf-8"))
        os.replace(tmp, archivo)
    except OSError as e:
        revocar(env, r.get("id"), archivo)
        raise SinEmisor("no_se_pudo_dejar:" + type(e).__name__) from e
    finally:
        del token
    return {"id": r.get("id"), "nombre": nombre, "archivo": str(archivo), "puerto": _puerto(env),
            "caduca": r.get("expires_at")}


def revocar(env: Mapping[str, str], tid: Optional[str], archivo: Optional[Path]) -> bool:
    """Revoca la credencial del puesto y borra su archivo. True si quedó revocada (o ya no existía)."""
    ok = tid is None
    if archivo is not None:
        try:
            Path(archivo).unlink(missing_ok=True)
        except OSError:
            log.warning("no se pudo borrar la credencial del puesto (caduca sola)")
    if tid:
        try:
            cliente_emisor(env).revoke(tid)
            ok = True
        except Exception as e:  # noqa: BLE001
            ok = getattr(e, "status", None) == 404
            if not ok:
                log.warning("no se pudo revocar la credencial del puesto (%s): caduca sola", type(e).__name__)
    return ok


def revocar_restos(env: Mapping[str, str]) -> int:
    """Al arrancar Monitor: revoca toda credencial que él emitió y siga activa (Monitor murió con el puesto abierto)."""
    try:
        c = cliente_emisor(env)
        n = 0
        for t in c.issued():
            if not t.get("revoked_at"):
                c.revoke(t["id"])
                n += 1
        return n
    except Exception:  # noqa: BLE001 - sin emisor o sin motor: nada que limpiar ahora (caducan solas)
        return 0


# ------------------------------------------------------------------------------------------- red fiable para enviar
def depende_de_internet(url: Optional[str]) -> bool:
    """Un portal en este equipo (127.0.0.1, localhost) no depende de internet. Sin URL conocida: sí (por prudencia)."""
    host = (urlsplit(url or "").hostname or "").lower()
    if not host:
        return True
    if host == "localhost":
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


def red_para_enviar(env: Mapping[str, str]) -> tuple[bool, str, dict]:
    """(se_puede, motivo, detalle). Solo True con mediciones reales, red utilizable y estable."""
    ruta = (env.get(ARCHIVO_TOKEN_ENV) or "").strip()
    if not ruta:
        return False, "Network Engine no está configurado en este Monitor: no hay mediciones de la red.", {}
    try:
        cc = _importar(env)
        v = cc.CauceReadClient.from_token_file(ruta, port=_puerto(env), timeout=3.0).connectivity()
    except Exception as e:  # noqa: BLE001
        return False, "Network Engine no responde: sin información de la red (no se da por buena).", \
            {"error": type(e).__name__}
    modo = ((v.get("engine") or {}).get("mode"))
    rec = v.get("recovery") or {}
    det = {"modo": modo, "estado": v.get("state"), "fase": rec.get("phase")}
    if modo != "real":
        return False, "Las mediciones de la red son SIMULADAS: inicie Cauce con «mediciones reales» para enviar a internet.", det
    if v.get("state") not in ("usable", "degraded"):
        return False, "No hay mediciones fiables de conectividad ahora mismo (sin conexión o sin medir).", det
    if "phase" not in rec:
        return False, "Este Network Engine no informa de la recuperación de la red: actualícelo.", det
    if not rec.get("unsafe_operations_allowed"):
        espera = rec.get("stable_in_s")
        return False, ("La red se está recuperando de un corte: espere a que esté estable"
                       + (f" (unos {espera:g} s)" if isinstance(espera, (int, float)) else "") + "."), det
    return True, "", det
