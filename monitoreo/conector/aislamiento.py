"""Capacidad de lanzar el conector con datos que NO son de laboratorio: BLOQUEADA salvo prueba positiva y vigente.

E13 · criterio de salida de docs/AISLAMIENTO_WINDOWS_ESPECIFICACION.md §5, implementado como comprobación ACTIVA (no una
bandera). `puede_lanzar()` devuelve True solo si se cumplen, en el momento de la llamada, las tres condiciones:

1. **Resultado de aceptación A1–A11 firmado por una persona y vigente** (`MONITOREO_AISLAMIENTO_RESULTADO`): el JSON que
   produce `scripts/aislamiento_windows_lanzador.py` en la máquina real, con veredicto
   `AISLAMIENTO_DEMOSTRADO_EN_ESTE_ENTORNO`, sin fallos, con A10 y A11, firmado con `scripts/firmar_aislamiento.py`.
   La firma es un HMAC-SHA256 con una clave guardada con DPAPI de la cuenta de Monitor
   (`MONITOREO_AISLAMIENTO_FIRMA_DPAPI`): la cuenta del conector no puede descifrarla ni, por tanto, falsificar la firma.
   Caduca a los `VIGENCIA_DIAS` días.
2. **La configuración del aislamiento existe** (`MONITOREO_AUTORRELLENO_AISLAMIENTO=cuenta_restringida`, la cuenta, su
   clave DPAPI, su carpeta de trabajo y el destino de red que la cuenta no debe alcanzar) y es la MISMA cuenta firmada.
3. **La sonda, ejecutada COMO esa cuenta en este momento, vuelve a dar DENEGADO** en la base, el `.env`, los respaldos,
   las claves y la red (`autorrelleno.aislamiento_lab.verificar`). Si alguien amplía los permisos de la cuenta, esto
   falla y el bloqueo vuelve: es la regresión que pide la especificación, y corre en cada llamada.

Cualquier fallo devuelve False con el motivo (sin rutas completas ni datos). Sin configurar, el motivo es el de siempre.
Lo que NO cubre (ver la especificación §3): un administrador o SYSTEM, un exploit de elevación, el cifrado en reposo.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

VARIABLE_RESULTADO = "MONITOREO_AISLAMIENTO_RESULTADO"
VARIABLE_FIRMA = "MONITOREO_AISLAMIENTO_FIRMA_DPAPI"
VARIABLE_PYTHON = "MONITOREO_AISLAMIENTO_PYTHON"          # Python con el que corre Forms como la cuenta
VARIABLE_FORMS = "MONITOREO_AISLAMIENTO_FORMS_DIR"         # carpeta de Forms (su código no debe ser escribible)
VEREDICTO_OK = "AISLAMIENTO_DEMOSTRADO_EN_ESTE_ENTORNO"
VIGENCIA_DIAS = 30
BASE = ("BLOQUEADO: no hay aislamiento de sistema operativo demostrado (usuario local distinto con ACL "
        "que niega la lectura de la base de Monitor y prueba negativa que lo confirme)")


def canonico(resultado: dict) -> bytes:
    """Lo que se firma: el resultado sin el propio campo de firma, en JSON canónico."""
    return json.dumps({k: v for k, v in resultado.items() if k != "firma"}, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":")).encode("utf-8")


def firma(resultado: dict, clave: bytes) -> str:
    return hmac.new(clave, canonico(resultado), hashlib.sha256).hexdigest()


def leer_clave_firma(ruta: Path) -> bytes:
    from ..autorrelleno import aislamiento_lab as al
    return al._dpapi(Path(ruta).read_bytes(), False)


def comprobar_resultado(resultado: dict, clave: bytes, ahora: datetime | None = None) -> list[str]:
    """Motivos por los que el resultado firmado NO vale (lista vacía = vale)."""
    fallos = []
    if not hmac.compare_digest(str(resultado.get("firma") or ""), firma(resultado, clave)):
        return ["FIRMA_NO_VALIDA"]
    if resultado.get("veredicto") != VEREDICTO_OK or resultado.get("fallos"):
        fallos.append("PRUEBAS_A1_A11_NO_SUPERADAS")
    if not resultado.get("A10") or not resultado.get("A11"):
        fallos.append("FALTAN_A10_A11")
    if not str(resultado.get("firmado_por") or "").strip():
        fallos.append("SIN_FIRMANTE")
    try:
        firmado = datetime.fromisoformat(str(resultado.get("firmado_en")))
        if firmado.tzinfo is None:
            firmado = firmado.replace(tzinfo=timezone.utc)
        if (ahora or datetime.now(timezone.utc)) - firmado > timedelta(days=VIGENCIA_DIAS):
            fallos.append("RESULTADO_VENCIDO")
    except (TypeError, ValueError):
        fallos.append("SIN_FECHA_DE_FIRMA")
    return fallos


def puede_lanzar(env: dict | None = None, verificar_ahora=None, ahora: datetime | None = None) -> tuple[bool, str]:
    env = dict(os.environ if env is None else env)
    ruta_res, ruta_clave = env.get(VARIABLE_RESULTADO, "").strip(), env.get(VARIABLE_FIRMA, "").strip()
    if not ruta_res or not ruta_clave:
        return False, BASE
    # 1. resultado firmado y vigente
    try:
        resultado = json.loads(Path(ruta_res).read_text("utf-8"))
        clave = leer_clave_firma(Path(ruta_clave))
    except Exception as e:  # noqa: BLE001 - nunca el texto: podría llevar rutas
        return False, f"BLOQUEADO: no se pudo leer el resultado firmado o su clave ({type(e).__name__})"
    fallos = comprobar_resultado(resultado, clave, ahora)
    if fallos:
        return False, "BLOQUEADO: resultado de aislamiento no válido: " + ", ".join(fallos)
    # 2. configuración de la cuenta, la misma que se firmó
    from ..autorrelleno import aislamiento_lab as al
    try:
        cfg = al.leer_config(env)
    except al.ErrorAislamiento as e:
        return False, f"BLOQUEADO: {e.codigo}"
    if cfg is None:
        return False, "BLOQUEADO: AISLAMIENTO_NO_CONFIGURADO (falta MONITOREO_AUTORRELLENO_AISLAMIENTO=cuenta_restringida)"
    if cfg.cuenta.lower() != str(resultado.get("cuenta_operativa") or "").lower():
        return False, "BLOQUEADO: la cuenta configurada no es la cuenta del resultado firmado"
    # 3. comprobación activa ahora mismo, como la cuenta
    python = env.get(VARIABLE_PYTHON, "").strip() or sys.executable
    try:
        # La sonda es un Python real como la cuenta: sin SYSTEMROOT no arranca en Windows (no respondería nunca).
        base = {"SYSTEMROOT": env.get("SYSTEMROOT") or os.environ.get("SYSTEMROOT") or r"C:\Windows", "PYTHONIOENCODING": "utf-8"}
        (verificar_ahora or al.verificar)(cfg, python, str(cfg.trabajo), al.entorno(base, cfg), env.get(VARIABLE_FORMS) or None)
    except al.ErrorAislamiento as e:
        fall = ",".join(((getattr(e, "informe", None) or {}).get("fallos") or [])[:6])
        return False, f"BLOQUEADO: la comprobación activa falló ({e.codigo}{': ' + fall if fall else ''})"
    return True, (f"AISLADO: resultado firmado por {resultado['firmado_por']} el {str(resultado['firmado_en'])[:10]} "
                  f"y comprobación activa superada ahora como «{cfg.cuenta}»")
