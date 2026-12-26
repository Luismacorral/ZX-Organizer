r"""
Compara la colección de C: con su copia del NAS (\\Nasflk01\retro\TOSEC-ZX).
No mira el pendrive del NAS ni H:/E: (esas se actualizan desde el pendrive).
SOLO LEE: no mueve, no copia y no borra nada.

Para FE y para TS cuenta los archivos de cada copia y dice:
  - si son iguales o no
  - qué archivos faltan en la copia (están en C: y no en la copia)
  - qué archivos sobran en la copia (están en la copia y no en C:)
  - qué archivos están en otra carpeta (mismo nombre y tamaño, distinta ruta)
  - qué archivos tienen distinto tamaño
  - (solo TS) carpetas que pasan de 255 elementos

Uso:
  python comparar_copias.py                 # FE y TS
  python comparar_copias.py --coleccion TS  # solo una

El resumen sale en pantalla y el detalle completo en registros\\COMPARAR_COPIAS_*.txt
"""
import argparse
import os
import sys
import time
from collections import defaultdict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

IGNORAR_ARCHIVOS = {"thumbs.db", "desktop.ini", ".ds_store", "zx_organizer_meta.json"}
MAX_TS = 255
NOMBRE = {"LOCAL": "C:", "NAS_RETRO": "NAS"}
NIVEL_RESUMEN = 4  # profundidad de carpeta con la que se agrupan las diferencias


def ignorar_dir(name: str) -> bool:
    n = name.lower()
    return n.startswith("@") or n.startswith("#recycle") or n.startswith("$recycle") \
        or n == "system volume information" or n.startswith(".")


def ignorar_archivo(name: str) -> bool:
    n = name.lower()
    return n in IGNORAR_ARCHIVOS or n.startswith("._") or n.startswith("~$")


def recorrer(base: str):
    """Devuelve (archivos, carpetas_llenas, errores)
    archivos: {ruta_rel_minusculas: (ruta_rel, tamaño)}
    carpetas_llenas: [(ruta_rel, nº elementos)] con más de MAX_TS elementos"""
    archivos, llenas, errores = {}, [], []
    pila = [""]
    while pila:
        rel = pila.pop()
        full = os.path.join(base, rel) if rel else base
        try:
            with os.scandir(full) as it:
                entradas = list(it)
        except OSError as e:
            errores.append(f"{rel or '(raíz)'}: {e}")
            continue
        visibles = 0
        for e in entradas:
            try:
                if e.is_dir(follow_symlinks=False):
                    if ignorar_dir(e.name):
                        continue
                    visibles += 1
                    pila.append(os.path.join(rel, e.name) if rel else e.name)
                elif e.is_file(follow_symlinks=False):
                    if ignorar_archivo(e.name):
                        continue
                    visibles += 1
                    r = os.path.join(rel, e.name) if rel else e.name
                    archivos[r.lower()] = (r, e.stat().st_size)
            except OSError as ex:
                errores.append(f"{os.path.join(rel, e.name)}: {ex}")
        if visibles > MAX_TS:
            llenas.append((rel or "(raíz)", visibles))
    return archivos, llenas, errores


def grupo(rel: str) -> str:
    partes = rel.split(os.sep)[:-1]
    return os.sep.join(partes[:NIVEL_RESUMEN]) or "(raíz)"


def mb(n: int) -> str:
    return f"{n / 1048576:,.1f} MB".replace(",", ".")


def comparar(local, copia):
    faltan = [local[k] for k in local.keys() - copia.keys()]
    sobran = [copia[k] for k in copia.keys() - local.keys()]
    tam = [(local[k][0], local[k][1], copia[k][1]) for k in local.keys() & copia.keys()
           if local[k][1] != copia[k][1]]
    mayus = [(local[k][0], copia[k][0]) for k in local.keys() & copia.keys()
             if local[k][0] != copia[k][0]]
    # ¿lo que "falta" está en realidad en otra carpeta de la copia?
    por_nombre = defaultdict(list)
    for r, s in sobran:
        por_nombre[(os.path.basename(r).lower(), s)].append(r)
    movidos, faltan_de_verdad = [], []
    for r, s in sorted(faltan):
        cand = por_nombre.get((os.path.basename(r).lower(), s))
        if cand:
            otro = cand.pop(0)
            movidos.append((r, otro))
        else:
            faltan_de_verdad.append((r, s))
    usados = {o.lower() for _, o in movidos}
    sobran_de_verdad = sorted((r, s) for r, s in sobran if r.lower() not in usados)
    return faltan_de_verdad, sobran_de_verdad, movidos, sorted(tam), sorted(mayus)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--coleccion", choices=["FE", "TS", "AMBAS"], default="AMBAS")
    args = ap.parse_args()

    print("Cargando la configuración de ZX Organizer...")
    import io
    import contextlib
    with contextlib.redirect_stdout(io.StringIO()):
        import app  # noqa: E402  (mismas rutas que la aplicación)

    colecciones = ["FE", "TS"] if args.coleccion == "AMBAS" else [args.coleccion]
    pantalla, detalle = [], []

    def p(s=""):
        print(s)
        pantalla.append(s)

    def d(s=""):
        detalle.append(s)

    hay_diferencias = False
    for coll in colecciones:
        # solo C: y el NAS (retro); el pendrive del NAS no se compara
        targets = [t for t in app._mirror_targets("TOSEC", coll) if t["label"] in ("LOCAL", "NAS_RETRO")]

        p("")
        p("=" * 70)
        p(f" {coll}")
        p("=" * 70)
        datos = {}
        for t in targets:
            base = t["base_path"]
            if not os.path.isdir(base):
                p(f"  {NOMBRE.get(t['label'], t['label']):<6} NO DISPONIBLE ({base})")
                continue
            t0 = time.time()
            print(f"  Leyendo {NOMBRE.get(t['label'], t['label'])} ({base})...", flush=True)
            archivos, llenas, errores = recorrer(base)
            total = sum(s for _, s in archivos.values())
            datos[t["label"]] = (t, archivos, llenas, errores)
            p(f"  {NOMBRE.get(t['label'], t['label']):<6} {len(archivos):>7} archivos  {mb(total):>14}   ({time.time() - t0:.0f} s)")

        if "LOCAL" not in datos:
            p("  No se puede leer la colección de C:, no hay con qué comparar.")
            continue
        _, local, llenas_l, err_l = datos["LOCAL"]

        for label0, (t, copia, llenas, errores) in datos.items():
            label = NOMBRE.get(label0, label0)
            if coll == "TS" and llenas:
                hay_diferencias = True
                p(f"  ¡OJO! en {label} hay {len(llenas)} carpeta(s) con más de {MAX_TS} elementos:")
                for r, n in sorted(llenas):
                    p(f"         {n:>4}  {r}")
            if errores:
                p(f"  ¡OJO! en {label} hay {len(errores)} carpeta(s)/archivo(s) que no se pudieron leer (ver registro)")
                d(f"--- {coll} {label}: errores de lectura ---")
                for e in errores:
                    d(f"    {e}")
                d()
            if label0 == "LOCAL":
                continue

            faltan, sobran, movidos, tam, mayus = comparar(local, copia)
            p("")
            if not (faltan or sobran or movidos or tam or mayus):
                p(f"  C: = {label}: IGUALES ✔")
                continue
            hay_diferencias = True
            p(f"  C: frente a {label}:")
            if faltan:
                p(f"     {len(faltan):>5} faltan en {label} (están en C:)")
            if sobran:
                p(f"     {len(sobran):>5} sobran en {label} (no están en C:)")
            if movidos:
                p(f"     {len(movidos):>5} están en otra carpeta")
            if tam:
                p(f"     {len(tam):>5} tienen distinto tamaño")
            if mayus:
                p(f"     {len(mayus):>5} cambian solo mayúsculas/minúsculas")

            # resumen por carpeta
            g = defaultdict(lambda: [0, 0, 0, 0])
            for r, _ in faltan:
                g[grupo(r)][0] += 1
            for r, _ in sobran:
                g[grupo(r)][1] += 1
            for r, _ in movidos:
                g[grupo(r)][2] += 1
            for r, _, _ in tam:
                g[grupo(r)][3] += 1
            p(f"     Por carpeta (faltan / sobran / en otra carpeta / tamaño):")
            for k in sorted(g):
                a, b, c, e = g[k]
                p(f"       {a:>4} {b:>4} {c:>4} {e:>4}   {k}")

            d("=" * 70)
            d(f"{coll}: C: ({datos['LOCAL'][0]['base_path']})")
            d(f"    frente a {label} ({t['base_path']})")
            d("=" * 70)
            if faltan:
                d(f"--- FALTAN en {label} ({len(faltan)}) ---")
                for r, s in faltan:
                    d(f"    {r}   [{s} bytes]")
                d()
            if sobran:
                d(f"--- SOBRAN en {label}, no están en C: ({len(sobran)}) ---")
                for r, s in sobran:
                    d(f"    {r}   [{s} bytes]")
                d()
            if movidos:
                d(f"--- EN OTRA CARPETA ({len(movidos)}) ---")
                for r, o in movidos:
                    d(f"    C:      {r}")
                    d(f"    {label}: {o}")
                    d()
            if tam:
                d(f"--- DISTINTO TAMAÑO ({len(tam)}) ---")
                for r, a, b in tam:
                    d(f"    {r}   C: {a} bytes / {label}: {b} bytes")
                d()
            if mayus:
                d(f"--- SOLO CAMBIAN MAYÚSCULAS/MINÚSCULAS ({len(mayus)}) ---")
                for a, b in mayus:
                    d(f"    C:      {a}")
                    d(f"    {label}: {b}")
                    d()

    p("")
    p("RESULTADO: " + ("hay diferencias (detalle en el registro)." if hay_diferencias
                       else "todas las copias son iguales a C:."))

    logdir = os.path.join(os.path.dirname(HERE), "registros")
    os.makedirs(logdir, exist_ok=True)
    log_path = os.path.join(logdir, f"COMPARAR_COPIAS_{datetime.now():%Y-%m-%d_%H-%M}.txt")
    with open(log_path, "w", encoding="utf-8") as f:
        f.write(f"Comparación de copias - {datetime.now():%d/%m/%Y %H:%M}\n")
        f.write("(solo lectura: no se ha cambiado nada)\n")
        f.write("\n".join(pantalla))
        f.write("\n\n\nDETALLE\n\n")
        f.write("\n".join(detalle) if detalle else "(sin diferencias)\n")
    print(f"\nRegistro: {log_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
