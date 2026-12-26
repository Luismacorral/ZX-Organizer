# -*- coding: utf-8 -*-
"""
Revisión de novedades de itch.io (y de VTRD, una vez al día) sin abrir la aplicación (para la tarea programada).

  python novedades_cli.py                 -> revisa las fuentes, descarga, renombra y avisa
  python novedades_cli.py --simular       -> solo mira qué hay (no descarga ni avisa)
  python novedades_cli.py --url URL       -> prueba con un juego concreto
"""
import argparse
import contextlib
import datetime
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.chdir(HERE)
os.environ.setdefault("ZX_NO_BROWSER", "1")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--simular", action="store_true")
    ap.add_argument("--url", default="")
    a = ap.parse_args()

    with contextlib.redirect_stdout(io.StringIO()):
        import app  # noqa: F401  (carga la configuración y registra las rutas)
    import novedades as nv
    import novedades_routes as nr

    if not nr.acquire_lock():
        print("Ya hay una revisión en marcha (o se cortó hace menos de 2 h). Salgo.")
        return 0
    logdir = os.path.join(os.path.dirname(HERE), "registros")
    os.makedirs(logdir, exist_ok=True)
    logpath = os.path.join(logdir, f"NOVEDADES_{datetime.datetime.now():%Y-%m-%d_%H-%M}.txt")
    try:
        print("Cargando el índice de tu colección...")
        nr.ensure_indexes(wait_s=900)
        eng = nv.Novedades(nr.make_ctx(), log=print)
        rep = nr.run_and_notify(eng, only_url=a.url or None, simulate=a.simular)
        print(f"\nJuegos con archivos nuevos: {len(rep['juegos'])}   omitidos: {len(rep['omitidos'])}   errores: {len(rep['errores'])}")
        for j in rep["juegos"]:
            for f in j["archivos"]:
                print(f"  {f.get('tosec')}  [{f.get('estado', 'simulado')}]")
        if rep.get("aviso"):
            print(rep["aviso"])
        with open(logpath, "w", encoding="utf-8") as f:
            f.write("\n".join(rep.get("log", [])) + "\n\n" + json.dumps(
                {k: rep[k] for k in ("juegos", "omitidos", "errores")}, ensure_ascii=False, indent=1))
        print(f"Registro: {logpath}")
    finally:
        nr.release_lock()
    if not a.url:
        revisar_vtrd(a.simular)
    return 0


def revisar_vtrd(simular: bool) -> None:
    """VTRD (vtrd.in): como mucho una vez cada 'cada_horas' (24 h por defecto)."""
    import vtrd as vt
    import vtrd_routes as vr
    try:
        eng = vt.Vtrd(vr.make_ctx(), log=print)
        if not vr.due(eng):
            print("\nVTRD: aún no toca revisar.")
            return
        if not vr.acquire_lock():
            print("\nVTRD: ya hay una revisión en marcha. Salgo.")
            return
        try:
            print("\nRevisando VTRD (vtrd.in)...")
            rep = vr.run_and_notify(eng, simulate=simular)
            print(f"VTRD: {len(rep['nuevos'])} nuevos, {len(rep['versiones'])} versiones nuevas, {len(rep['errores'])} errores")
        finally:
            vr.release_lock()
    except Exception as e:
        print(f"VTRD falló: {e}")


if __name__ == "__main__":
    sys.exit(main())
