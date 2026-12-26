# -*- coding: utf-8 -*-
"""Rutas /api/vtrd/* de la pestaña "VTRD" y ayuda para la tarea programada."""
from __future__ import annotations

import json
import os
import threading
import time
import traceback
from datetime import datetime
from typing import Any, Dict

from flask import Blueprint, jsonify, request

import vtrd as vt

bp = Blueprint("vtrd", __name__)
H: Dict[str, Any] = {}
_run: Dict[str, Any] = {"running": False, "progress": "", "lines": [], "error": None, "started": 0}
_lock = threading.Lock()


def make_ctx() -> Dict[str, Any]:
    cfg = H["CONFIG"]
    return {
        "data_dir": os.path.dirname(H["settings_path"]()),
        "temp_path": cfg.get("TEMP_PATH", r"C:\ZX\TOSEC\TEMP"),
        "fe_path": lambda: H["CONFIG"]["FE_PATH"],
        "logs_dir": os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "registros"),
    }


def lock_path() -> str:
    return os.path.join(make_ctx()["data_dir"], "vtrd.lock")


def acquire_lock() -> bool:
    p = lock_path()
    if os.path.exists(p) and time.time() - os.path.getmtime(p) < 2 * 3600:
        return False
    with open(p, "w") as f:
        f.write(str(os.getpid()))
    return True


def release_lock() -> None:
    try:
        os.remove(lock_path())
    except OSError:
        pass


def last_path() -> str:
    return os.path.join(make_ctx()["data_dir"], "vtrd_ultimo_informe.json")


def run_and_notify(eng: vt.Vtrd, simulate: bool = False, progress=None) -> Dict[str, Any]:
    rep = eng.run(simulate=simulate, progress=progress)
    rep["aviso"] = None
    ctx = make_ctx()
    try:
        os.makedirs(ctx["logs_dir"], exist_ok=True)
        tag = "simulacion" if simulate else "revision"
        with open(os.path.join(ctx["logs_dir"], f"VTRD_{tag}_{rep['id']}.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(rep.get("log", [])) + "\n\n")
            for it in rep["nuevos"] + rep["versiones"]:
                f.write(f"{'NUEVO  ' if it['tipo'] == 'nuevo' else 'VERSIÓN'}  {it['carpeta']}\\{it['letra']}\\{it['base']}\n")
                f.write(f"         {it['url']}\n")
            for e in rep["errores"]:
                f.write(f"ERROR    {e}\n")
    except OSError:
        pass
    if not simulate:
        try:   # el aviso usa el mismo bot de Telegram que Novedades
            import novedades as nv
            import novedades_routes as nr
            neng = nv.Novedades(nr.make_ctx())
            if neng.cfg.get("telegram_activo", True) and neng.cfg.get("telegram_token"):
                msg = vt.telegram_summary(rep)
                if msg:
                    neng.telegram(msg)
                    rep["aviso"] = "Telegram enviado"
        except Exception as e:
            rep["aviso"] = f"Telegram falló: {e}"
    try:
        with open(last_path(), "w", encoding="utf-8") as f:
            json.dump(rep, f, ensure_ascii=False)
    except OSError:
        pass
    return rep


def due(eng: vt.Vtrd) -> bool:
    """¿Toca revisar en la tarea programada?"""
    if not eng.cfg.get("activo", True):
        return False
    ult = eng.load_state().get("ultima")
    if not ult:
        return True
    try:
        horas = (datetime.now() - datetime.strptime(ult, "%Y-%m-%d %H:%M")).total_seconds() / 3600
    except ValueError:
        return True
    return horas >= float(eng.cfg.get("cada_horas") or 24) - 0.25


@bp.route("/api/vtrd/config", methods=["GET", "POST"])
def vtrd_config():
    eng = vt.Vtrd(make_ctx())
    if request.method == "POST":
        eng.save_cfg(request.get_json(force=True) or {})
    return jsonify({"success": True, "config": eng.cfg})


@bp.route("/api/vtrd/run", methods=["POST"])
def vtrd_run():
    data = request.get_json(force=True) or {}
    with _lock:
        if _run["running"]:
            return jsonify({"success": False, "error": "ya hay una revisión en marcha"})
        if not acquire_lock():
            return jsonify({"success": False, "error": "ya hay una revisión en marcha (quizá la tarea programada)"})
        _run.update({"running": True, "progress": "Empezando...", "lines": [], "error": None, "started": time.time()})

    def work():
        try:
            eng = vt.Vtrd(make_ctx(), log=lambda s: _run["lines"].append(s))
            rep = run_and_notify(eng, simulate=bool(data.get("simular")),
                                 progress=lambda s: _run.update({"progress": s}))
            if rep.get("aviso") and "falló" in rep["aviso"]:
                _run["error"] = rep["aviso"]
        except Exception as e:
            _run["error"] = f"{e}"
            _run["lines"].append(traceback.format_exc())
        finally:
            release_lock()
            _run["running"] = False

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"success": True})


@bp.route("/api/vtrd/status")
def vtrd_status():
    eng = vt.Vtrd(make_ctx())
    st = eng.load_state()
    last = None
    try:
        with open(last_path(), encoding="utf-8") as f:
            last = json.load(f)
            last.pop("log", None)
    except Exception:
        pass
    pend = st["pendientes"]
    for p in pend:   # ¿siguen en TEMP?
        for a in p["archivos"]:
            a["existe"] = os.path.isfile(os.path.join(eng.temp_dir, a["temp"]))
        if p.get("anterior"):
            p["anterior"]["archivos"] = eng.find_local(p["anterior"].get("base"), p["carpeta"])
    return jsonify({
        "success": True, "running": _run["running"], "progress": _run["progress"], "lines": _run["lines"][-40:],
        "error": _run["error"], "ultima": st.get("ultima"), "conocidos": len(st["conocidos"]),
        "pendientes": pend, "historial": st["historial"][:10], "ultimo": last,
        "temp_dir": eng.temp_dir, "vtrd_dir": eng.vtrd_dir, "vtrd_existe": os.path.isdir(eng.vtrd_dir),
        "pasados": (st.get("pasados") or [])[:30],
    })


def _wrap(fn):
    try:
        return jsonify({"success": True, **(fn() or {})})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})


@bp.route("/api/vtrd/accept", methods=["POST"])
def vtrd_accept():
    d = request.get_json(force=True) or {}
    eng = vt.Vtrd(make_ctx())
    if d.get("todos"):
        def all_():
            ok, errs = 0, []
            for p in list(eng.load_state()["pendientes"]):
                try:
                    eng.to_collection(p["url"], sustituir=bool(d.get("sustituir")) and p.get("tipo") == "version")
                    ok += 1
                except Exception as e:
                    errs.append(f"{p['base']}: {e}")
            return {"pasados": ok, "errores": errs}
        return _wrap(all_)
    return _wrap(lambda: eng.to_collection(d.get("url", ""), sustituir=bool(d.get("sustituir"))))


@bp.route("/api/vtrd/discard", methods=["POST"])
def vtrd_discard():
    d = request.get_json(force=True) or {}
    return _wrap(lambda: vt.Vtrd(make_ctx()).discard(d.get("url", "")))


@bp.route("/api/vtrd/forget", methods=["POST"])
def vtrd_forget():
    d = request.get_json(force=True) or {}
    return _wrap(lambda: vt.Vtrd(make_ctx()).forget(d.get("url", "")))


@bp.route("/api/vtrd/rename", methods=["POST"])
def vtrd_rename():
    d = request.get_json(force=True) or {}
    return _wrap(lambda: {"nuevo": vt.Vtrd(make_ctx()).rename_pending(d.get("url", ""), d.get("temp", ""),
                                                                       d.get("nuevo", ""))})


@bp.route("/api/vtrd/test", methods=["POST"])
def vtrd_test():
    """Lee una sola lista para ver que vtrd.in responde y se entiende; guarda el HTML para revisarlo."""
    def t():
        eng = vt.Vtrd(make_ctx())
        page = vt.BASE_URL + "games.php?t=x"
        raw = eng.get(page)
        ctx = make_ctx()
        os.makedirs(ctx["logs_dir"], exist_ok=True)
        with open(os.path.join(ctx["logs_dir"], "VTRD_prueba_games_x.html"), "wb") as f:
            f.write(raw)
        rows = vt.parse_list(raw, page)
        if not rows:
            raise RuntimeError("vtrd.in responde, pero no entiendo la lista (guardada en registros\\VTRD_prueba_games_x.html)")
        ej = [vt.build_name(r["titulo"], r["firma"], r["version"], r["carpeta"]) for r in rows[:3]]
        return {"msg": f"vtrd.in responde: la lista X tiene {len(rows)} juegos. Ejemplo: " + " · ".join(ej)}
    return _wrap(t)


def init_vtrd(app, helpers: Dict[str, Any]) -> None:
    H.update(helpers)
    app.register_blueprint(bp)
