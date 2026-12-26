# -*- coding: utf-8 -*-
"""
Mueve los archivos de disco (.dsk, .mgt, .scl, .trd) de 01 AÑOS (FE) a carpetas DISCOS:

  1982-1993 CLASICOS/<año>/<letra>/archivo      -> <año>/<letra>/DISCOS/archivo
  19XX SIN FECHA/<letra>/archivo                -> <letra>/DISCOS/archivo
  1994-20XX HOMEBREW/<década>/<año>/archivo     -> <año>/DISCOS/archivo
  1994-20XX HOMEBREW/<década>/<año>/<rango>/... -> <año>/DISCOS/archivo   (sale del rango)

No se tocan: cintas (.tap, .tzx), .z80, lo que ya esté en DISCOS, y los discos que estén
en otras subcarpetas (p. ej. las revistas WOOT): esos se listan como "se deja".

Uso:
  python mover_discos_anios.py "P:\\TOSEC-ZX\\ZX_v41.11_FE"            -> solo simula
  python mover_discos_anios.py "P:\\TOSEC-ZX\\ZX_v41.11_FE" --aplicar  -> mueve
(se le puede pasar la carpeta de la colección FE o directamente la de 01 AÑOS)
"""
import collections
import datetime
import os
import re
import sys

DISK = {".dsk", ".mgt", ".scl", ".trd"}
RANGE = re.compile(r"^\[?([0-9A-Z#]{1,4})\s?-\s?([0-9A-Z#]{1,4})\]?$", re.I)
LETTER = re.compile(r"^([A-Z]|123|#)$", re.I)
HERE = os.path.dirname(os.path.abspath(__file__))


def find_years_root(base):
    """Acepta la carpeta FE o la de 01 AÑOS (sin escribir la Ñ en el .bat)."""
    if os.path.basename(os.path.normpath(base)).upper().startswith("01 A"):
        return base
    for d in os.listdir(base):
        if d.upper().startswith("01 A") and d.upper().endswith("OS") and os.path.isdir(os.path.join(base, d)):
            return os.path.join(base, d)
    return None


def plan(root):
    rows = []  # (estado, origen_rel, destino_rel, nota)
    for dirpath, _dirs, files in os.walk(root):
        rel = os.path.relpath(dirpath, root).replace("\\", "/")
        parts = [] if rel == "." else rel.split("/")
        for f in files:
            if os.path.splitext(f)[1].lower() not in DISK:
                continue
            src = f"{rel}/{f}" if parts else f
            if any(p.upper() == "DISCOS" or p.upper() == "_DISCOS" for p in parts):
                continue  # ya está en su sitio
            sec = parts[0].upper() if parts else ""
            dest, note = None, ""
            if sec.startswith("1982-1993"):
                if len(parts) == 3 and LETTER.match(parts[2]):
                    dest = f"{parts[0]}/{parts[1]}/{parts[2]}/DISCOS"
                else:
                    note = "clásicos: no está directamente en una carpeta de letra"
            elif sec.startswith("19XX"):
                if len(parts) == 2 and LETTER.match(parts[1]):
                    dest = f"{parts[0]}/{parts[1]}/DISCOS"
                else:
                    note = "sin fecha: no está directamente en una carpeta de letra"
            elif sec.startswith("1994-20XX"):
                if len(parts) == 3:
                    dest = f"{parts[0]}/{parts[1]}/{parts[2]}/DISCOS"
                elif len(parts) == 4 and RANGE.match(parts[3]):
                    dest = f"{parts[0]}/{parts[1]}/{parts[2]}/DISCOS"
                    note = f"sale del rango {parts[3]}"
                else:
                    note = "está en una subcarpeta que no es un rango (" + "/".join(parts[3:]) + ")"
            else:
                note = "fuera de las secciones conocidas"
            if dest is None:
                rows.append(("SE DEJA", src, "", note))
                continue
            if os.path.exists(os.path.join(root, *dest.split("/"), f)):
                rows.append(("CONFLICTO", src, f"{dest}/{f}", "ya hay un archivo con ese nombre en DISCOS"))
            else:
                rows.append(("MOVER", src, f"{dest}/{f}", note))
    # dos discos que irían al mismo sitio
    cnt = collections.Counter(r[2].lower() for r in rows if r[0] == "MOVER")
    return [("CONFLICTO", r[1], r[2], "dos archivos irían al mismo destino")
            if r[0] == "MOVER" and cnt[r[2].lower()] > 1 else r for r in rows]


def resumen(rows):
    st = collections.Counter(r[0] for r in rows)
    print(f"  Discos a mover: {st.get('MOVER', 0)}")
    ext = collections.Counter(os.path.splitext(r[1])[1].lower() for r in rows if r[0] == "MOVER")
    if ext:
        print("  Por formato: " + ", ".join(f"{k} {v}" for k, v in sorted(ext.items())))
    sec = collections.Counter(r[1].split("/")[0] for r in rows if r[0] == "MOVER")
    for k, v in sorted(sec.items()):
        print(f"    {k}: {v}")
    dests = collections.Counter(r[2].rsplit("/", 1)[0] for r in rows if r[0] == "MOVER")
    print(f"  Carpetas DISCOS que se usan o se crean: {len(dests)}")
    out = sum(1 for r in rows if r[3].startswith("sale del rango"))
    if out:
        print(f"  Discos que salen de un rango a la raíz del año: {out}")
    for estado in ("CONFLICTO", "SE DEJA"):
        lst = [r for r in rows if r[0] == estado]
        if lst:
            print(f"\n  {estado} ({len(lst)}):")
            for r in lst[:40]:
                print(f"    {r[1]}  ->  {r[3]}")
            if len(lst) > 40:
                print(f"    ... y {len(lst) - 40} más (están en el registro)")


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    aplicar = "--aplicar" in sys.argv
    if not args:
        print(__doc__)
        return 1
    base = args[0]
    if not os.path.isdir(base):
        print(f"No encuentro la carpeta: {base}")
        return 1
    root = find_years_root(base)
    if not root:
        print(f"No encuentro la carpeta 01 AÑOS dentro de: {base}")
        return 1
    print(f"\nCarpeta: {root}\n")
    rows = plan(root)
    if not rows:
        print("  No hay ningún disco fuera de su carpeta DISCOS. Nada que hacer.")
        return 0
    resumen(rows)
    if not aplicar:
        print("\nSIMULACIÓN: no se ha movido nada.")
        return 0

    stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M")
    logdir = os.path.join(os.path.dirname(HERE), "registros")
    os.makedirs(logdir, exist_ok=True)
    log_path = os.path.join(logdir, f"DISCOS_01_AÑOS_{stamp}.txt")
    moved = errors = 0
    with open(log_path, "w", encoding="utf-8") as lg:
        lg.write(f"# Discos a carpetas DISCOS - {datetime.datetime.now():%Y-%m-%d %H:%M}\n# Carpeta: {root}\n\n")
        for estado, src, dst, note in rows:
            if estado != "MOVER":
                lg.write(f"{estado}: {src}  ({note})\n")
                continue
            s = os.path.join(root, *src.split("/"))
            d = os.path.join(root, *dst.split("/"))
            try:
                if os.path.exists(d):
                    raise FileExistsError("ya existe en destino")
                os.makedirs(os.path.dirname(d), exist_ok=True)
                os.rename(s, d)
                lg.write(f"{src}  ->  {dst}\n")
                moved += 1
            except Exception as e:
                lg.write(f"ERROR {src}: {e}\n")
                print(f"  ERROR {src}: {e}")
                errors += 1
    # comprobación
    left = [r for r in plan(root) if r[0] == "MOVER"]
    print(f"\nMovidos: {moved}   Errores: {errors}   Pendientes tras mover: {len(left)}")
    print(f"Registro: {log_path}")
    print("Hecho, sin errores." if not errors and not left else "Revisa los avisos de arriba.")
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
