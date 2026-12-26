# -*- coding: utf-8 -*-
"""
Renombra DISCOS -> _DISCOS en la carpeta de un año de FE (01 AÑOS/1994-20XX HOMEBREW/<década>/<año>)
en el NAS, el pendrive y, si se indica, otras rutas (p. ej. el disco externo H:).
Si ya existen las dos carpetas, pasa el contenido de DISCOS a _DISCOS sin sobrescribir.

  python renombrar_discos_anio.py 2026                 -> simula
  python renombrar_discos_anio.py 2026 --aplicar       -> lo hace
  python renombrar_discos_anio.py 2026 --extra "H:\\Spectrum\\ZX_v41.11_FE" --aplicar
"""
import argparse
import contextlib
import io
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def decade_of(year: int) -> str:
    d = year // 10 * 10
    return f"{d}-{d + 9}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("anio", type=int)
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--extra", action="append", default=[])
    ap.add_argument("--incluir-local", action="store_true")
    a = ap.parse_args()
    with contextlib.redirect_stdout(io.StringIO()):
        import app
    bases = [(t["label"], t["base_path"]) for t in app._mirror_targets("TOSEC", "FE")
             if a.incluir_local or t["label"] != "LOCAL"]
    bases += [("EXTRA", x) for x in a.extra]
    rel = os.path.join("01 AÑOS", "1994-20XX HOMEBREW", decade_of(a.anio), str(a.anio))
    for label, base in bases:
        y = os.path.join(base, rel)
        print(f"\n[{label}] {y}")
        if not os.path.isdir(y):
            print("   no se encuentra (¿apagado o sin ese año?): se omite")
            continue
        old, new = os.path.join(y, "DISCOS"), os.path.join(y, "_DISCOS")
        if not os.path.isdir(old):
            print("   no hay carpeta DISCOS" + (" (ya está _DISCOS)" if os.path.isdir(new) else ""))
            continue
        if not os.path.isdir(new):
            print(f"   DISCOS -> _DISCOS ({len(os.listdir(old))} archivos)")
            if a.aplicar:
                os.rename(old, new)
            continue
        moved = dup = 0
        for f in os.listdir(old):
            if os.path.exists(os.path.join(new, f)):
                dup += 1
                continue
            moved += 1
            if a.aplicar:
                shutil.move(os.path.join(old, f), os.path.join(new, f))
        print(f"   ya existen las dos: {moved} archivos pasan a _DISCOS, {dup} repetidos se quedan en DISCOS")
        if a.aplicar and not os.listdir(old):
            os.rmdir(old)
    print("\nHECHO." if a.aplicar else "\nSIMULACIÓN: no se ha cambiado nada.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
