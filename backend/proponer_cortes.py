# -*- coding: utf-8 -*-
"""
Calcula unos rangos alfabéticos IGUALES para una carpeta que existe en FE y en TS
(p. ej. HOMEBREW PAGO), con el menor número de rangos de letras completas en que
quepan los archivos de las dos colecciones dejando margen para crecer.

  python proponer_cortes.py --fe "05 SELECCIONES/MISCELANEA/HOMEBREW PAGO" --ts "04 SELECCIONES/MISCELANEA/HOMEBREW PAGO"
  -> imprime en la última línea los cortes, p. ej.  123-F,G-O,P-Z
"""
import argparse
import contextlib
import io
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import repartir_rangos_ts as rr  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--fe", required=True)
    ap.add_argument("--ts", required=True)
    ap.add_argument("--max", type=int, default=255)
    ap.add_argument("--margen", type=int, default=50, help="huecos libres que se quieren dejar por rango")
    a = ap.parse_args()
    with contextlib.redirect_stdout(io.StringIO()):
        import app
    sc = app.scanner
    counts = {}
    for coll, rel in (("FE", a.fe), ("TS", a.ts)):
        base = next(t["base_path"] for t in app._mirror_targets("TOSEC", coll) if t["label"] == "LOCAL")
        tdir = os.path.join(base, *rel.replace("\\", "/").split("/"))
        if not os.path.isdir(tdir):
            print(f"No existe: {tdir}", file=sys.stderr)
            return 1
        c = {}
        n = 0
        for o in rr._sources(sc, tdir):
            for it in rr._items(tdir, o):
                b = rr.bucket_of(it)
                c[b] = c.get(b, 0) + 1
                n += 1
        print(f"{coll}: {n} archivos a repartir", file=sys.stderr)
        for b, v in c.items():
            counts[b] = max(counts.get(b, 0), v)
    target = a.max - a.margen
    ranges, _total = rr.plan_ranges(counts, target)
    if not ranges:
        ranges, _total = rr.plan_ranges(counts, a.max)
    if not ranges:
        print("No se puede repartir", file=sys.stderr)
        return 1
    print("Propuesta: " + ", ".join(f"{x}-{y} ({n})" for x, y, n in ranges), file=sys.stderr)
    print(",".join(f"{x}-{y}" for x, y, _n in ranges))
    return 0


if __name__ == "__main__":
    sys.exit(main())
