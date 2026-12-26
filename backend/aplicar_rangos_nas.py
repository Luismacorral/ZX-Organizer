# -*- coding: utf-8 -*-
"""
Aplica en los NAS (no en LOCAL) unos rangos alfabéticos ya decididos a una carpeta de TS,
moviendo dentro de cada rango los archivos y las subcarpetas que estén sueltos.

Uso (desde backend, con el Python de la aplicación):
  python aplicar_rangos_nas.py --carpeta "03 HOMEBREW/AUTORES" --rangos "123-F,G-O,P-Z"
  python aplicar_rangos_nas.py --carpeta "03 HOMEBREW/AUTORES" --rangos "123-F,G-O,P-Z" --aplicar

Sin --aplicar solo simula. No toca las carpetas que empiezan por "_" (p. ej. _DISCOS),
ni DISCOS, ni otras carpetas de rango. Si una subcarpeta ya existe dentro del rango,
junta su contenido (sin sobrescribir: lo repetido se deja y se avisa).
"""
import argparse
import contextlib
import datetime
import io
import os
import shutil
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def first_char(name):
    s = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).upper()
    for ch in s:
        if ch.isdigit():
            return "0"
        if "A" <= ch <= "Z":
            return ch
    return "0"


def parse_ranges(text):
    out = []
    for r in [x.strip() for x in text.split(",") if x.strip()]:
        a, b = [p.strip().upper() for p in r.split("-", 1)]
        out.append((r, "0" if a[0].isdigit() else a[0], b[-1]))
    return out


def range_for(name, ranges):
    c = first_char(name)
    for r, a, b in ranges:
        if (c == "0" and a == "0") or (a <= c <= b) or (a == "0" and "A" <= c <= b):
            return r
    return ranges[-1][0]


def merge_dir(src, dst, log, label):
    """Mueve el contenido de src dentro de dst sin sobrescribir."""
    left = 0
    for it in os.listdir(src):
        s, d = os.path.join(src, it), os.path.join(dst, it)
        if os.path.exists(d):
            if os.path.isdir(s) and os.path.isdir(d):
                left += merge_dir(s, d, log, label)
            else:
                left += 1
                log.append(f"[{label}] REPETIDO, se deja: {s}")
            continue
        shutil.move(s, d)
    try:
        os.rmdir(src)
    except OSError:
        pass
    return left


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--carpeta", required=True)
    ap.add_argument("--rangos", required=True)
    ap.add_argument("--aplicar", action="store_true")
    a = ap.parse_args()
    ranges = parse_ranges(a.rangos)
    names = {r for r, _x, _y in ranges}

    print("Cargando la configuración de ZX Organizer...")
    with contextlib.redirect_stdout(io.StringIO()):
        import app  # noqa: E402
    sc = app.scanner
    rel = os.path.join(*a.carpeta.replace("\\", "/").strip("/").split("/"))
    targets = [t for t in app._mirror_targets("TOSEC", "TS") if t["label"] != "LOCAL"]
    log = [f"# Rangos {a.rangos} en {a.carpeta} (NAS) - {datetime.datetime.now():%Y-%m-%d %H:%M}"]
    total_err = 0
    for t in targets:
        tdir = os.path.join(t["base_path"], rel)
        print(f"\n[{t['label']}] {tdir}")
        if not os.path.isdir(tdir):
            print("   No se encuentra la carpeta: se omite (¿está encendido el NAS?)")
            continue
        items = [x for x in os.listdir(tdir)
                 if x not in names and not x.startswith("_") and x.upper() != "DISCOS"
                 and not (os.path.isdir(os.path.join(tdir, x)) and sc._is_range_folder(x))]
        plan = {}
        for x in items:
            plan.setdefault(range_for(x, ranges), []).append(x)
        existing = {r: (len(os.listdir(os.path.join(tdir, r))) if os.path.isdir(os.path.join(tdir, r)) else 0) for r in names}
        print(f"   Sueltos por repartir: {len(items)}")
        for r, _x, _y in ranges:
            print(f"     {r}: {len(plan.get(r, []))} nuevos" + (f" (ya tiene {existing[r]})" if existing[r] else ""))
        if not a.aplicar or not items:
            continue
        moved = err = 0
        for r, _x, _y in ranges:
            os.makedirs(os.path.join(tdir, r), exist_ok=True)
        for r, lst in plan.items():
            for x in lst:
                s, d = os.path.join(tdir, x), os.path.join(tdir, r, x)
                try:
                    if os.path.exists(d):
                        if os.path.isdir(s) and os.path.isdir(d):
                            left = merge_dir(s, d, log, t["label"])
                            log.append(f"[{t['label']}] {x}  ->  {r}/{x} (juntada)")
                            if left:
                                err += 1
                                print(f"   {x}: quedan {left} archivos repetidos sin mover")
                        else:
                            raise FileExistsError("ya existe en el rango")
                    else:
                        shutil.move(s, d)
                        log.append(f"[{t['label']}] {x}  ->  {r}/{x}")
                    moved += 1
                except Exception as e:
                    err += 1
                    log.append(f"[{t['label']}] ERROR {x}: {e}")
                    print(f"   ERROR {x}: {e}")
        print(f"   Movidos: {moved}   Avisos: {err}")
        print("   Ahora: " + ", ".join(f"{r} ({len(os.listdir(os.path.join(tdir, r)))})" for r, _x, _y in ranges))
        total_err += err
    if not a.aplicar:
        print("\nSIMULACIÓN: no se ha movido nada.")
        return 0
    logdir = os.path.join(os.path.dirname(HERE), "registros")
    os.makedirs(logdir, exist_ok=True)
    path = os.path.join(logdir, f"RANGOS_NAS_{datetime.datetime.now():%Y-%m-%d_%H-%M}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(log) + "\n")
    print(f"\nRegistro: {path}")
    print("Hecho, sin avisos." if not total_err else "Hecho, con avisos (mira el registro).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
