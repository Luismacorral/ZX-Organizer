# -*- coding: utf-8 -*-
"""
Revisa FE y TS (C:, NAS y pendrive) y arregla dos fallos de colocación:

 1) Carpetas de rango con corchetes duplicadas: si existe "[Q-Z]" junto a "Q-Z",
    el contenido de "[Q-Z]" pasa a "Q-Z" (sin sobrescribir) y "[Q-Z]" se borra si queda vacía.
 2) Archivos sueltos en una carpeta repartida en rangos: p. ej. un .tap en
    "_SUPER SELECTION/S" cuando S tiene SA-SPA y SPE-SW; se mueve al rango que le toca.
    Solo cintas y snapshots (.tap .tzx .z80 .sna...). Los de disco no se tocan.

Uso (desde backend, con el Python de la aplicación):
  python revisar_rangos.py              -> simula y lo cuenta
  python revisar_rangos.py --aplicar    -> lo hace
  python revisar_rangos.py --solo-local -> solo C:
"""
import argparse
import contextlib
import datetime
import io
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import smart_dest as sd  # noqa: E402

TAPE_EXT = {".tap", ".tzx", ".z80", ".sna", ".pzx", ".szx", ".csw", ".slt"}
MAX_DEPTH = 6


def is_range(name):
    return bool(sd.is_struct_segment(name) and sd.parse_range(name))


def bare(name):
    return name.strip().strip("[]").strip().lower()


def merge_dir(src, dst, log, label, apply):
    """Mueve el contenido de src dentro de dst sin sobrescribir. Devuelve (movidos, repetidos)."""
    moved = dup = 0
    for it in sorted(os.listdir(src)):
        s, d = os.path.join(src, it), os.path.join(dst, it)
        if os.path.exists(d):
            if os.path.isdir(s) and os.path.isdir(d):
                m, r = merge_dir(s, d, log, label, apply)
                moved += m
                dup += r
            else:
                dup += 1
                log.append(f"[{label}] REPETIDO, se deja: {s}")
            continue
        moved += 1
        log.append(f"[{label}] {s}  ->  {d}")
        if apply:
            shutil.move(s, d)
    if apply:
        try:
            os.rmdir(src)
            log.append(f"[{label}] carpeta vacía borrada: {src}")
        except OSError:
            pass
    return moved, dup


def scan(base, label, apply, log, stats, depth=0, rel=""):
    path = os.path.join(base, rel) if rel else base
    try:
        entries = list(os.scandir(path))
    except OSError:
        return
    dirs = [e.name for e in entries if e.is_dir()]
    files = [e.name for e in entries if e.is_file()]
    ranges = sorted([d for d in dirs if is_range(d) and not d.startswith("[")], key=sd._natural)

    # 1) [X] junto a X
    for d in dirs:
        if d.startswith("[") and d.endswith("]"):
            twin = next((x for x in dirs if x != d and not x.startswith("[") and bare(x) == bare(d)), None)
            if twin:
                print(f"   [{label}] {rel or '.'}: '{d}' duplicada de '{twin}'")
                m, r = merge_dir(os.path.join(path, d), os.path.join(path, twin), log, label, apply)
                stats["corchetes"] += 1
                stats["movidos"] += m
                stats["repetidos"] += r

    # 2) archivos sueltos en carpeta con rangos
    if ranges:
        for f in files:
            ext = os.path.splitext(f)[1].lower()
            if ext not in sd.SPECTRUM_EXT:
                continue
            if ext not in TAPE_EXT:
                continue  # discos: hay colecciones de disco con letras sueltas a propósito
            title = sd.parse_name(f).get("title") or f
            key = sd.sort_key(title)
            pick = next((r for r in ranges if sd.title_in_range(key, sd.parse_range(r))), None)
            if not pick:
                log.append(f"[{label}] AVISO sin rango para: {os.path.join(path, f)}")
                stats["avisos"] += 1
                continue
            dst = os.path.join(path, pick, f)
            print(f"   [{label}] {rel}/{f}  ->  {pick}/")
            if os.path.exists(dst):
                log.append(f"[{label}] YA ESTABA en {pick}, se deja el suelto: {os.path.join(path, f)}")
                stats["repetidos"] += 1
                continue
            log.append(f"[{label}] {os.path.join(path, f)}  ->  {dst}")
            stats["sueltos"] += 1
            if apply:
                shutil.move(os.path.join(path, f), dst)

    if depth + 1 >= MAX_DEPTH:
        return
    for d in sorted(dirs):
        if not os.path.isdir(os.path.join(path, d)):
            continue  # ya fusionada
        if rel == "" and d.upper().startswith("00 "):
            continue  # 00 TOSEC ALL / 00 CARPETAS: no se tocan
        scan(base, label, apply, log, stats, depth + 1, f"{rel}/{d}" if rel else d)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--solo-local", action="store_true")
    a = ap.parse_args()

    print("Cargando la configuración de ZX Organizer...")
    with contextlib.redirect_stdout(io.StringIO()):
        import app  # noqa: E402
    log = [f"# Revisión de rangos - {datetime.datetime.now():%Y-%m-%d %H:%M} - {'APLICADO' if a.aplicar else 'SIMULACIÓN'}"]
    stats = {"corchetes": 0, "movidos": 0, "sueltos": 0, "repetidos": 0, "avisos": 0}
    for coll in ("FE", "TS"):
        for t in app._mirror_targets("TOSEC", coll):
            if a.solo_local and t["label"] != "LOCAL":
                continue
            base = t["base_path"]
            print(f"\n== {coll} [{t['label']}] {base}")
            if not os.path.isdir(base):
                print("   No se encuentra: se omite (¿está encendido el NAS?)")
                continue
            scan(base, f"{t['label']} {coll}", a.aplicar, log, stats)
    print("\nResumen: "
          f"{stats['corchetes']} carpetas con corchetes duplicadas ({stats['movidos']} elementos a pasar), "
          f"{stats['sueltos']} archivos sueltos a meter en su rango, "
          f"{stats['repetidos']} repetidos que se dejan, {stats['avisos']} avisos.")
    logdir = os.path.join(os.path.dirname(HERE), "registros")
    os.makedirs(logdir, exist_ok=True)
    path = os.path.join(logdir, f"REVISAR_RANGOS_{'aplicado' if a.aplicar else 'simulacion'}_{datetime.datetime.now():%Y-%m-%d_%H-%M}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(log) + "\n")
    print(f"Registro: {path}")
    if not a.aplicar:
        print("SIMULACIÓN: no se ha movido nada.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
