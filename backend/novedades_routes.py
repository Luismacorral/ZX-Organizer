# -*- coding: utf-8 -*-
"""Rutas /api/news/* de la pestaña "Novedades" y contexto compartido con novedades_cli.py."""
from __future__ import annotations

import os
import threading
import time
import traceback
from typing import Any, Dict, Optional

from flask import Blueprint, jsonify, request

import novedades as nv
import smart_routes as sr

bp = Blueprint("news", __name__)
H: Dict[str, Any] = {}
_run: Dict[str, Any] = {"running": False, "progress": "", "lines": [], "last": None, "error": None, "started": 0}
_lock = threading.Lock()
SECRET_KEYS = ("itch_api_key", "telegram_token", "anthropic_api_key", "itch_cookie")


def make_ctx() -> Dict[str, Any]:
    cfg = H["CONFIG"]
    return {
        "data_dir": os.path.dirname(H["settings_path"]()),
        "temp_path": cfg.get("TEMP_PATH", r"C:\ZX\TOSEC\TEMP"),
        "scanner": H["get_scanner"]() if H.get("get_scanner") else None,
        "get_index": sr._ready_index,
        "get_catalog": lambda: sr._fstate.get("cat") if sr._fstate.get("status") == "ready" else None,
        "final_dir": sr._final_dir,
        "logs_dir": os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "registros"),
    }


def ensure_indexes(wait_s: float = 0) -> bool:
    """Pone a cargar el índice de carpetas y el catálogo; espera si se pide."""
    if sr._state["status"] == "empty":
        sr._load_or_build_async(False)
    if sr._fstate["status"] == "empty":
        sr._catalog_async(False)
    t0 = time.time()
    while wait_s and time.time() - t0 < wait_s:
        if sr._state["status"] in ("ready", "error") and sr._fstate["status"] in ("ready", "error"):
            break
        time.sleep(1)
    return sr._state["status"] == "ready"


def dest_dir() -> str:
    eng = nv.Novedades(make_ctx())
    return (eng.cfg.get("carpeta_destino") or "").strip() or make_ctx()["temp_path"]


def lock_path() -> str:
    return os.path.join(make_ctx()["data_dir"], "novedades.lock")


def acquire_lock() -> bool:
    """Evita dos revisiones a la vez (la pestaña y la tarea programada)."""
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


def _masked(cfg: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(cfg)
    for k in SECRET_KEYS:
        v = out.get(k) or ""
        out[k] = ("••••" + v[-4:]) if v else ""
        out[k + "_set"] = bool(v)
    return out


def run_and_notify(eng: nv.Novedades, only_url: Optional[str] = None, simulate: bool = False,
                   progress=None) -> Dict[str, Any]:
    rep = eng.run(only_url=only_url, simulate=simulate, progress=progress)
    rep["aviso"] = None
    try:   # copia legible del registro en registros\ (también de las simulaciones)
        import json as _json
        d = make_ctx()["logs_dir"]
        os.makedirs(d, exist_ok=True)
        tag = "simulacion" if simulate else "revision"
        with open(os.path.join(d, f"NOVEDADES_{tag}_{rep['id']}.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(rep.get("log", [])) + "\n\n" + _json.dumps(
                {k: rep.get(k) for k in ("juegos", "omitidos", "errores", "fuentes", "base", "al_dia_hasta")},
                ensure_ascii=False, indent=1, default=str))
    except Exception:
        pass
    if not simulate and eng.cfg.get("telegram_activo", True) and eng.cfg.get("telegram_token"):
        msg = nv.telegram_summary(rep)
        if msg:
            try:
                eng.telegram(msg)
                rep["aviso"] = "Telegram enviado"
            except Exception as e:
                rep["aviso"] = f"Telegram falló: {e}"
                rep["errores"].append(rep["aviso"])
        if rep.get("aviso"):
            eng._save_report(rep)
    return rep


@bp.route("/api/news/config", methods=["GET", "POST"])
def news_config():
    eng = nv.Novedades(make_ctx())
    if request.method == "POST":
        data = request.get_json(force=True) or {}
        for k in SECRET_KEYS:          # si viene enmascarada, no se toca
            if k in data and (data[k] or "").startswith("••••"):
                data.pop(k)
        eng.save_cfg(data)
    return jsonify({"success": True, "config": _masked(eng.cfg), "defaults": {"reglas": nv.DEFAULT_CFG["reglas"]}})


@bp.route("/api/news/run", methods=["POST"])
def news_run():
    data = request.get_json(force=True) or {}
    with _lock:
        if _run["running"] or not acquire_lock():
            return jsonify({"success": False, "error": "ya hay una revisión en marcha (quizá la tarea programada)"})
        _run.update(running=True, progress="Preparando...", lines=[], error=None, started=time.time())

    def work():
        try:
            _run["progress"] = "Cargando el índice de tu colección..."
            ensure_indexes(wait_s=600)
            eng = nv.Novedades(make_ctx(), log=lambda s: _run["lines"].append(s))
            rep = run_and_notify(eng, only_url=(data.get("url") or "").strip() or None,
                                 simulate=bool(data.get("simular")),
                                 progress=lambda s: _run.__setitem__("progress", s))
            _run["last"] = rep
        except Exception as e:
            traceback.print_exc()
            _run["error"] = str(e)
        finally:
            release_lock()
            _run["running"] = False
            _run["progress"] = ""

    threading.Thread(target=work, daemon=True).start()
    return jsonify({"success": True})


@bp.route("/api/news/status")
def news_status():
    ensure_indexes(0)
    eng = nv.Novedades(make_ctx())
    st = eng.load_state()
    return jsonify({
        "success": True, "version": nv.VERSION, "running": _run["running"], "progress": _run["progress"],
        "lines": _run["lines"][-60:], "error": _run["error"], "last": _run["last"],
        "ultima": st.get("ultima"), "vistos": len(st.get("games", {})),
        "indice": sr._state["status"], "catalogo": sr._fstate["status"],
        "informes": eng.reports()[:20],
        "destino": dest_dir(), "cache": os.path.join(make_ctx()["data_dir"], "novedades_descargas"),
    })


@bp.route("/api/news/report")
def news_report():
    eng = nv.Novedades(make_ctx())
    rid = request.args.get("id") or ""
    r = eng.report(rid)
    if not r:
        return jsonify({"success": False, "error": "no existe ese informe"})
    temp = dest_dir()
    for j in r.get("juegos", []):
        for f in j.get("archivos", []):
            f["en_temp_ahora"] = bool(f.get("temp")) and os.path.exists(os.path.join(temp, f["temp"]))
    return jsonify({"success": True, "report": r})


@bp.route("/api/news/rename", methods=["POST"])
def news_rename():
    """Cambia el nombre de un archivo de TEMP (y lo apunta en el informe)."""
    data = request.get_json(force=True) or {}
    old, new = (data.get("old") or "").strip(), nv._safe_filename((data.get("new") or "").strip())
    temp = dest_dir()
    if not old or not new or "/" in old or "\\" in old:
        return jsonify({"success": False, "error": "nombre no válido"})
    if os.path.splitext(new)[1].lower() != os.path.splitext(old)[1].lower():
        new += os.path.splitext(old)[1]
    src, dst = os.path.join(temp, old), os.path.join(temp, new)
    if not os.path.exists(src):
        return jsonify({"success": False, "error": "ya no está en TEMP"})
    if os.path.exists(dst) and src.lower() != dst.lower():
        return jsonify({"success": False, "error": "ya hay un archivo con ese nombre en TEMP"})
    os.rename(src, dst)
    eng = nv.Novedades(make_ctx())
    rid = data.get("report")
    r = eng.report(rid) if rid else None
    if r:
        for j in r.get("juegos", []):
            for f in j.get("archivos", []):
                if f.get("temp") == old:
                    f["temp"] = new
                    f["tosec"] = new
                    f["destinos"] = eng.destinations(new, {"title": j["titulo"], "tags_text": j.get("etiquetas", ""),
                                                           "description": "", "_files": []}, [])
        eng._save_report(r)
    return jsonify({"success": True, "new": new})


@bp.route("/api/news/forget", methods=["POST"])
def news_forget():
    data = request.get_json(force=True) or {}
    url = nv.normalize_game_url(data.get("url") or "")
    eng = nv.Novedades(make_ctx())
    st = eng.load_state()
    if url and url in st["games"]:
        st["games"].pop(url)
        eng.save_state(st)
    return jsonify({"success": True})


@bp.route("/api/news/test", methods=["POST"])
def news_test():
    what = (request.get_json(force=True) or {}).get("what")
    eng = nv.Novedades(make_ctx())
    try:
        if what == "telegram":
            eng.telegram("✅ ZX Organizer: los avisos de novedades llegarán aquí.")
            return jsonify({"success": True, "msg": "Mensaje de prueba enviado"})
        if what == "telegram_chat":
            ch = eng.telegram_find_chat()
            if not ch:
                return jsonify({"success": False, "error": "Escribe primero cualquier cosa a tu bot en Telegram y vuelve a pulsar"})
            eng.save_cfg({"telegram_chat_id": str(ch["id"])})
            return jsonify({"success": True, "msg": f"Chat encontrado: {ch['nombre']} ({ch['id']})", "chat_id": str(ch["id"])})
        if what == "muro":
            if not eng.cfg.get("itch_cookie"):
                return jsonify({"success": False, "error": "pega primero la cookie"})
            items = eng.collect_wall(since_days=7)
            try:
                d = make_ctx()["logs_dir"]
                os.makedirs(d, exist_ok=True)
                with open(os.path.join(d, "NOVEDADES_muro_prueba.txt"), "w", encoding="utf-8") as f:
                    f.write("\n".join(eng.log_lines) + "\n\nJuegos:\n" + "\n".join(i["url"] for i in items))
            except Exception:
                pass
            return jsonify({"success": True, "msg": f"Muro leído: {len(items)} juegos con novedades a la vista (detalle en registros\\NOVEDADES_muro_prueba.txt)"})
        if what == "itch":
            u = eng.itch_check()
            return jsonify({"success": True, "msg": f"Clave válida: usuario {u['usuario']}"})
        if what == "ia":
            r = nv.ask_claude(eng.cfg, "Responde solo JSON.", 'Devuelve {"ok": true}', max_tokens=20)
            if not r:
                return jsonify({"success": False, "error": "falta la clave de Claude o la IA está desactivada"})
            return jsonify({"success": True, "msg": "Claude responde correctamente"})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)})
    return jsonify({"success": False, "error": "prueba desconocida"})


def init_news(app, helpers: Dict[str, Any]) -> None:
    H.update(helpers)
    app.register_blueprint(bp)
