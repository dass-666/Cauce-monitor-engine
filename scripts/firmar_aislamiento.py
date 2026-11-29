"""E13 · Firma humana del resultado de aislamiento A1–A11 (docs/AISLAMIENTO_WINDOWS_ESPECIFICACION.md §5, punto 2).

La ejecuta UNA PERSONA en la cuenta de Windows que corre Monitor, después de revisar el resultado de
`scripts/aislamiento_windows_lanzador.py` obtenido en esta máquina. No firma nada que no haya superado A1–A11.

- Crea (si no existe) la clave de firma: 32 bytes aleatorios cifrados con DPAPI de ESTA cuenta (la cuenta del conector
  no puede descifrarla). Nunca se muestra ni va al .env.
- Escribe un resultado firmado (HMAC-SHA256) con: la cuenta OPERATIVA del conector (la permanente, F4), quién firma,
  cuándo, y la huella SHA-256 del resultado original. `conector.aislamiento.puede_lanzar()` lo exige vigente (30 días)
  ADEMÁS de la comprobación activa como la cuenta.

Uso:
  python scripts\\firmar_aislamiento.py RESULTADO_A1_A11.json --cuenta cauce_conector \\
         --clave datos\\claves\\firma_aislamiento.dpapi --salida datos\\claves\\aislamiento_firmado.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("resultado")
    ap.add_argument("--cuenta", required=True, help="cuenta OPERATIVA del conector (la permanente)")
    ap.add_argument("--clave", required=True, help="archivo DPAPI de la clave de firma (se crea si no existe)")
    ap.add_argument("--salida", required=True)
    ap.add_argument("--firmante", help="nombre de quien firma (si no, se pregunta)")
    ap.add_argument("--confirmo", action="store_true", help="no preguntar FIRMO (solo pruebas automáticas)")
    a = ap.parse_args(argv)
    if sys.platform != "win32":
        print("Solo Windows (DPAPI).", file=sys.stderr)
        return 2
    from monitoreo.autorrelleno import aislamiento_lab as al
    from monitoreo.conector import aislamiento as ai
    bruto = Path(a.resultado).read_bytes()
    r = json.loads(bruto)
    if r.get("veredicto") != ai.VEREDICTO_OK or r.get("fallos") or not r.get("A10") or not r.get("A11"):
        print("NO SE FIRMA: el resultado no supera A1–A11 (veredicto, fallos, A10 o A11).", file=sys.stderr)
        return 1
    firmante = (a.firmante or input("Nombre de quien revisó y firma: ")).strip()
    if not firmante:
        return 1
    if not a.confirmo and input(f"Escribe FIRMO para firmar el aislamiento de «{a.cuenta}»: ").strip() != "FIRMO":
        print("No se firmó nada.")
        return 1
    ruta_clave = Path(a.clave)
    if not ruta_clave.exists():
        ruta_clave.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(ruta_clave, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(al._dpapi(secrets.token_bytes(32), True))
    clave = ai.leer_clave_firma(ruta_clave)
    firmado = {"version": 1, "veredicto": r["veredicto"], "fallos": [], "A10": r["A10"], "A11": r["A11"],
               "cuenta_prueba": r.get("cuenta"), "cuenta_operativa": a.cuenta, "fuente_sha256": hashlib.sha256(bruto).hexdigest(),
               "firmado_por": firmante, "firmado_en": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    firmado["firma"] = ai.firma(firmado, clave)
    Path(a.salida).parent.mkdir(parents=True, exist_ok=True)
    Path(a.salida).write_text(json.dumps(firmado, ensure_ascii=False, indent=1), "utf-8")
    print(f"Resultado firmado: {a.salida}. Vigencia: {ai.VIGENCIA_DIAS} días. puede_lanzar() además lo comprueba "
          "activamente como la cuenta en cada llamada.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
