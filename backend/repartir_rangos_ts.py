# -*- coding: utf-8 -*-
"""
Reparte en más rangos alfabéticos las carpetas de un año de TS
(01 AÑOS/1994-20XX HOMEBREW/<década>/<año>/<TAPs|TZXs|...>/[123-L], [M-Z]...)
cuando se pasan del máximo de archivos.

Uso (desde la carpeta backend, con el entorno de la aplicación):
    python repartir_rangos_ts.py                 -> SOLO muestra la propuesta (no toca nada)
    python repartir_rangos_ts.py --aplicar       -> crea los rangos y mueve los archivos
Opciones:
    --anio 2026          año a repartir (por defecto 2026)
    --tipo TAPs          solo ese tipo (por defecto: los que tengan rangos y se pasen del máximo)
    --max 255            máximo de archivos que admite una carpeta en TS (255)
    --rangos 4           número de rangos (si no se indica, el mínimo que quepa en --max)
    --cortes 123-C,D-F,G-L,M-P,Q-S,T-Z   rangos exactos (iguales en todas las carpetas)
    --coleccion FE       la colección FE (rangos directamente en la carpeta del año)
    --extra RUTA         otra copia de la colección (p. ej. el disco externo)

Los cortes se hacen siempre en letras completas (123-D, E-K, L-R...), que es como
la aplicación decide el rango de cada juego en 01 AÑOS de TS, así que en cuanto
existan las carpetas nuevas la aplicación las usa sin más cambios.

Se aplica igual en LOCAL y en los NAS (los mismos que usa la aplicación).
Se escribe un registro de todos los movimientos en TEMP.
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
import unicodedata
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

BUCKETS = ["123"] + [chr(c) for c in range(ord("A"), ord("Z") + 1)]


def bucket_of(name: str) -> str:
    """Igual que la aplicación: primer carácter alfanumérico del nombre."""
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c)).upper()
    for ch in s:
        if ch.isdigit():
            return "123"
        if "A" <= ch <= "Z":
            return ch
    return "123"


def best_partition(counts, k):
    """Parte la lista de cubetas (en orden) en k tramos seguidos minimizando el máximo."""
    n = len(counts)
    pre = [0]
    for c in counts:
        pre.append(pre[-1] + c)
    INF = float("inf")
    # dp[j][i] = mejor máximo usando j tramos para las i primeras cubetas
    dp = [[INF] * (n + 1) for _ in range(k + 1)]
    cut = [[0] * (n + 1) for _ in range(k + 1)]
    dp[0][0] = 0
    for j in range(1, k + 1):
        for i in range(1, n + 1):
            for p in range(j - 1, i):
                v = max(dp[j - 1][p], pre[i] - pre[p])
                if v < dp[j][i]:
                    dp[j][i] = v
                    cut[j][i] = p
    # reconstruir
    bounds = []
    i = n
    for j in range(k, 0, -1):
        p = cut[j][i]
        bounds.append((p, i))
        i = p
    bounds.reverse()
    return dp[k][n], bounds


def range_name(first_bucket: str, last_bucket: str, bracketed: bool) -> str:
    a = first_bucket
    b = last_bucket if last_bucket != "123" else "A"
    # "123" solo nunca queda suelto: siempre se junta con letras (123-A como mínimo)
    name = f"{a}-{b}"
    return f"[{name}]" if bracketed else name


def plan_ranges(counts_by_bucket, max_per_range, force_k=None):
    counts = [counts_by_bucket.get(b, 0) for b in BUCKETS]
    total = sum(counts)
    ks = [force_k] if force_k else range(1, len(BUCKETS) + 1)
    for k in ks:
        if k > len(BUCKETS):
            break
        worst, bounds = best_partition(counts, k)
        # el primer tramo debe incluir al menos la A (los nombres "123-X")
        if bounds and bounds[0][1] < 2:
            continue
        if force_k or worst <= max_per_range:
            return [(BUCKETS[a], BUCKETS[b - 1], sum(counts[a:b])) for a, b in bounds], total
    return None, total


LOOSE = "."   # "los archivos sueltos de la propia carpeta" (carpeta todavía sin rangos)


def _sources(sc, tdir):
    """Carpetas de rango existentes; si no hay, los archivos sueltos de la carpeta."""
    olds = [d for d in os.listdir(tdir) if os.path.isdir(os.path.join(tdir, d)) and sc._is_range_folder(d)]
    return olds if olds else [LOOSE]


def _items(tdir, o):
    """Elementos a repartir: todo lo de una carpeta de rango, o solo los archivos sueltos."""
    if o == LOOSE:
        return [f for f in os.listdir(tdir) if os.path.isfile(os.path.join(tdir, f))]
    return os.listdir(os.path.join(tdir, o))


def main():
    ap = argparse.ArgumentParser(description="Repartir en rangos alfabéticos carpetas de TS que pasan del máximo")
    ap.add_argument("--anio", type=int, default=None, help="año de 01 AÑOS a repartir")
    ap.add_argument("--tipo", default=None)
    ap.add_argument("--carpeta", action="append", default=[],
                    help="carpeta de TS (relativa a la colección) a repartir; se puede repetir")
    ap.add_argument("--max", type=int, default=255)
    ap.add_argument("--rangos", type=int, default=None)
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--cortes", default=None,
                    help='rangos exactos, p. ej. "123-C,D-F,G-L,M-P,Q-S,T-Z" (iguales en todas las carpetas)')
    ap.add_argument("--coleccion", default="TS", choices=["TS", "FE"],
                    help="colección (TS por defecto; FE para sus años en 01 AÑOS)")
    ap.add_argument("--extra", action="append", default=[],
                    help="otra copia de la colección donde aplicar lo mismo (p. ej. H:\\Spectrum\\ZX_v41.11_FE)")
    args = ap.parse_args()
    if not args.carpeta and not args.anio:
        args.anio = 2026

    print("Cargando la configuración de ZX Organizer...")
    import io
    import contextlib
    with contextlib.redirect_stdout(io.StringIO()):
        import app  # noqa: E402  (usa exactamente las mismas rutas que la aplicación)
    sc = app.scanner
    targets = app._mirror_targets("TOSEC", args.coleccion)
    for i, x in enumerate(args.extra, 1):
        if os.path.isdir(x):
            targets.append({"label": f"EXTRA{i}", "base_path": x})
        else:
            print(f"(no se encuentra {x}: se omite)")
    local = next((t for t in targets if t["label"] == "LOCAL"), targets[0])
    LB = local["base_path"]

    # Unidades a revisar: (ruta relativa a la colección TS, etiqueta)
    units = []
    if args.anio:
        decade = sc._get_decade_range(args.anio)
        rel_year = os.path.join("01 AÑOS", "1994-20XX HOMEBREW", decade, str(args.anio))
        if not os.path.isdir(os.path.join(LB, rel_year)):
            print(f"No existe la carpeta: {os.path.join(LB, rel_year)}")
            return 1
        if args.coleccion == "FE":
            # en FE los rangos están directamente en la carpeta del año (y _DISCOS, _READY64 aparte)
            units.append((rel_year, str(args.anio)))
        else:
            tipos = [args.tipo] if args.tipo else sorted(
                d for d in os.listdir(os.path.join(LB, rel_year)) if os.path.isdir(os.path.join(LB, rel_year, d)))
            for tp in tipos:
                units.append((os.path.join(rel_year, tp), f"{args.anio}/{tp}"))
    for c in args.carpeta:
        rel = os.path.join(*c.replace("\\", "/").strip("/").split("/"))
        if not os.path.isdir(os.path.join(LB, rel)):
            print(f"No existe la carpeta: {os.path.join(LB, rel)}")
            continue
        units.append((rel, c.replace("\\", "/").strip("/")))

    print(f"\nColección {args.coleccion}: {LB}")
    print(f"Destinos: {', '.join(t['label'] + ' = ' + t['base_path'] for t in targets)}")
    print(f"Máximo de archivos por carpeta: {args.max}" + (f" · rangos: {args.rangos}" if args.rangos else "") + "\n")

    plans = []
    for rel, label in units:
        tdir = os.path.join(LB, rel)
        if not os.path.isdir(tdir):
            continue
        olds = _sources(sc, tdir)
        explicit = bool(args.carpeta) or bool(args.tipo)
        if olds == [LOOSE] and args.anio and not args.carpeta:
            continue  # en 01 AÑOS solo se reparten tipos que ya tienen rangos
        counts, current = {}, {}
        for o in olds:
            items = _items(tdir, o)
            current["(sueltos)" if o == LOOSE else o] = len(items)
            for it in items:
                b = bucket_of(it)
                counts[b] = counts.get(b, 0) + 1
        over = max(current.values()) > args.max
        print(f"== {label}: ahora {', '.join(f'{k} ({v})' for k, v in sorted(current.items()))}")
        if args.cortes:
            fixed = []
            for part in args.cortes.split(","):
                a, b = [x.strip().upper() for x in part.split("-", 1)]
                if a not in BUCKETS or b not in BUCKETS:
                    print(f"   rango no válido: {part}")
                    return 1
                ia, ib = BUCKETS.index(a), BUCKETS.index(b)
                fixed.append((a, b, sum(counts.get(x, 0) for x in BUCKETS[ia:ib + 1])))
            covered = [x for a, b, _n in fixed for x in BUCKETS[BUCKETS.index(a):BUCKETS.index(b) + 1]]
            if sorted(covered, key=BUCKETS.index) != BUCKETS or len(covered) != len(BUCKETS):
                print("   los rangos de --cortes tienen que cubrir de 123 a Z sin huecos ni repeticiones")
                return 1
            if sorted(o for o in olds if o != LOOSE) == sorted(f"{a}-{b}" for a, b, _n in fixed):
                print("   ya tiene esos rangos: no se toca.\n")
                continue
            over = explicit = True
        if not over and not explicit:
            print("   ninguna carpeta pasa del máximo: no se toca.\n")
            continue
        if not over and explicit and not args.rangos:
            print("   no pasa del máximo: no se toca.\n")
            continue
        ranges, total = (fixed, sum(counts.values())) if args.cortes else plan_ranges(counts, args.max, args.rangos)
        if not ranges:
            print("   no se puede repartir con ese máximo.\n")
            continue
        real_olds = [o for o in olds if o != LOOSE]
        bracketed = all(o.startswith("[") for o in real_olds) if real_olds else False  # sin corchetes, como el resto de la colección
        new = [(range_name(a, b, bracketed), a, b, n) for a, b, n in ranges]
        print("   reparto propuesto: " + ", ".join(f"{nm} ({n})" for nm, _a, _b, n in new))
        big = [(nm, n) for nm, _a, _b, n in new if n > args.max]
        near = [(nm, n) for nm, _a, _b, n in new if args.max - 40 < n <= args.max]
        if big:
            print("   ¡OJO! pasan del máximo: " + ", ".join(f"{nm} ({n})" for nm, n in big) + " -> usa más rangos")
        elif near:
            print("   aviso: cerca del máximo: " + ", ".join(f"{nm} ({n} de {args.max})" for nm, n in near))
        subdirs = [d for d in os.listdir(tdir) if os.path.isdir(os.path.join(tdir, d)) and not sc._is_range_folder(d)]
        if subdirs:
            print("   no se tocan: " + ", ".join(subdirs))
        print("   por letra: " + " ".join(f"{b}:{counts[b]}" for b in BUCKETS if counts.get(b)) + "\n")
        plans.append((rel, label, new))

    if not plans:
        print("Nada que hacer.")
        return 0
    if not args.aplicar:
        print("SIMULACIÓN: no se ha movido nada. Para hacerlo de verdad, añade --aplicar.")
        return 0

    log_lines = [f"# Reparto de rangos {args.coleccion} - {datetime.now():%Y-%m-%d %H:%M:%S}"]
    errors = 0
    for t in targets:
        for rel, label, new in plans:
            tdir = os.path.join(t["base_path"], rel)
            if not os.path.isdir(tdir):
                print(f"[{t['label']}] no existe {tdir}: se omite")
                log_lines.append(f"[{t['label']}] OMITIDO (no existe) {tdir}")
                continue
            letter_to_new = {}
            for nm, a, b, _n in new:
                ia, ib = BUCKETS.index(a), BUCKETS.index(b)
                for x in BUCKETS[ia:ib + 1]:
                    letter_to_new[x] = nm
                os.makedirs(os.path.join(tdir, nm), exist_ok=True)
            new_names = {n[0] for n in new}
            here_olds = [d for d in os.listdir(tdir) if os.path.isdir(os.path.join(tdir, d))
                         and sc._is_range_folder(d) and d not in new_names]
            # Las carpetas que coincidan en nombre con una nueva también se revisan, y los sueltos
            check = [LOOSE] + here_olds + [n[0] for n in new]
            moved = 0
            for o in check:
                if o != LOOSE and not os.path.isdir(os.path.join(tdir, o)):
                    continue
                for it in _items(tdir, o):
                    dest_name = letter_to_new[bucket_of(it)]
                    if dest_name == o:
                        continue
                    src = os.path.join(tdir, it) if o == LOOSE else os.path.join(tdir, o, it)
                    dst = os.path.join(tdir, dest_name, it)
                    shown = it if o == LOOSE else f"{o}/{it}"
                    if os.path.exists(dst):
                        errors += 1
                        msg = f"[{t['label']}] YA EXISTE, no se mueve: {label}/{shown}"
                        print(msg)
                        log_lines.append(msg)
                        continue
                    try:
                        shutil.move(src, dst)
                        moved += 1
                        log_lines.append(f"[{t['label']}] {label}/{shown}  ->  {label}/{dest_name}/{it}")
                    except Exception as e:
                        errors += 1
                        msg = f"[{t['label']}] ERROR moviendo {label}/{shown}: {e}"
                        print(msg)
                        log_lines.append(msg)
            for o in here_olds:
                odir = os.path.join(tdir, o)
                try:
                    if os.path.isdir(odir) and not os.listdir(odir):
                        os.rmdir(odir)
                        log_lines.append(f"[{t['label']}] carpeta vacía eliminada: {label}/{o}")
                except Exception as e:
                    log_lines.append(f"[{t['label']}] no se pudo eliminar {label}/{o}: {e}")
            counts = {n[0]: len(os.listdir(os.path.join(tdir, n[0]))) for n in new}
            print(f"[{t['label']}] {label}: {moved} movidos -> " + ", ".join(f"{k} ({v})" for k, v in counts.items()))

    # Que Copia rápida vuelva a leer las carpetas en el próximo arranque
    try:
        import json
        meta_path = os.path.join(os.path.dirname(app._settings_path()), "smart_index_meta.json")
        if os.path.exists(meta_path):
            with open(meta_path, "r", encoding="utf-8") as f:
                meta = json.load(f)
            meta["format"] = 0
            with open(meta_path, "w", encoding="utf-8") as f:
                json.dump(meta, f)
    except Exception:
        pass

    temp = app.CONFIG.get("TEMP_PATH") or HERE
    logdir = os.path.join(os.path.dirname(HERE), "registros")
    os.makedirs(logdir, exist_ok=True)
    log_path = os.path.join(logdir, f"REPARTO_RANGOS_{args.coleccion}_{datetime.now():%Y-%m-%d_%H-%M}.txt")
    try:
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("\n".join(log_lines) + "\n")
        print(f"\nRegistro: {log_path}")
    except Exception as e:
        print(f"\nNo se pudo escribir el registro: {e}")
    print("Hecho, sin errores." if not errors else f"Hecho, con {errors} avisos (mira el registro).")
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
