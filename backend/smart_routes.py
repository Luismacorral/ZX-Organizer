# -*- coding: utf-8 -*-
"""
Endpoints Flask para la pestaña "Especiales" (destinos inteligentes).

Se registra desde app.py con:
    from smart_routes import init_smart
    init_smart(app, helpers)

helpers es un dict con las funciones/objetos de app.py que necesitamos, para no
duplicar lógica (rutas, mirrors NAS, staging...).
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import traceback
from datetime import datetime
from typing import Any, Dict, List

from flask import Blueprint, jsonify, request

import smart_dest as sd

bp = Blueprint("smart", __name__)
INDEX_FORMAT = 2   # subir si cambia lo que se guarda en el índice
H: Dict[str, Any] = {}

_state: Dict[str, Any] = {
    "index": None,          # SmartIndex
    "status": "empty",      # empty | loading | building | ready | error
    "error": None,
    "dirty": False,         # la colección cambió desde el último índice
    "version": None,        # versión TOSEC del índice
    "progress": "",
}
_lock = threading.RLock()


# ---------------------------------------------------------------------------
# Rutas de ficheros persistentes (junto al config.json de %APPDATA%\ZXOrganizer)
# ---------------------------------------------------------------------------
def _data_dir() -> str:
    return os.path.dirname(H["settings_path"]())


def _index_path() -> str:
    return os.path.join(_data_dir(), "smart_index.json.gz")


def _meta_path() -> str:
    return os.path.join(_data_dir(), "smart_index_meta.json")


def _user_config_path() -> str:
    return os.path.join(_data_dir(), "smart_config.json")


def _ignore_path() -> str:
    return os.path.join(_data_dir(), "smart_ignore.json")


def _read_json(path: str, default):
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return default


def _write_json(path: str, data) -> None:
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print(f"[SMART] No se pudo guardar {path}: {e}")


def _new_index() -> sd.SmartIndex:
    idx = sd.SmartIndex(_read_json(_user_config_path(), {}))
    idx.ignore = _read_json(_ignore_path(), {"sync_names": [], "sync_categories": []})
    return idx


def _bases() -> Dict[str, str]:
    return {"FE": H["get_collection_base_path"]("FE"), "TS": H["get_collection_base_path"]("TS")}


# ---------------------------------------------------------------------------
# Carga / construcción en segundo plano
# ---------------------------------------------------------------------------
def _load_or_build_async(force_build: bool = False) -> None:
    with _lock:
        if _state["status"] in ("loading", "building"):
            return
        _state["status"] = "building" if force_build else "loading"
        _state["error"] = None

    def run():
        try:
            idx = _new_index()
            cfg_ver = str(H["CONFIG"].get("VERSION") or "")
            meta0 = _read_json(_meta_path(), {})
            if not force_build and os.path.exists(_index_path()) and meta0.get("format") == INDEX_FORMAT:
                _state["progress"] = "Cargando índice guardado..."
                if idx.load(_index_path()):
                    meta = meta0
                    with _lock:
                        _state.update(index=idx, status="ready", version=meta.get("version"),
                                      dirty=bool(meta.get("dirty")), progress="")
                    return
            with _lock:
                _state["status"] = "building"
            _state["progress"] = "Leyendo las carpetas de FE y TS (la primera vez tarda un poco)..."
            t0 = time.time()
            idx.build(sd.make_os_lister(_bases(), idx.cfg))
            _state["progress"] = "Guardando índice..."
            idx.save(_index_path())
            _write_json(_meta_path(), {"format": INDEX_FORMAT, "version": cfg_ver, "built_at": idx.built_at, "dirty": False,
                                       "seconds": round(time.time() - t0, 1)})
            with _lock:
                _state.update(index=idx, status="ready", version=cfg_ver, dirty=False, progress="")
            print(f"[SMART] Índice construido en {time.time() - t0:.1f}s: {idx.stats()}")
        except Exception as e:
            traceback.print_exc()
            with _lock:
                _state.update(status="error", error=str(e), progress="")

    threading.Thread(target=run, daemon=True).start()


def mark_dirty() -> None:
    """Llamar cuando se copien cosas a carpetas especiales por otras vías (Multicopia)."""
    _state["dirty"] = True
    meta = _read_json(_meta_path(), {})
    if meta:
        meta["dirty"] = True
        _write_json(_meta_path(), meta)


def _ready_index():
    idx = _state.get("index")
    if _state["status"] != "ready" or idx is None:
        return None
    return idx


def _save_index_async(idx: sd.SmartIndex) -> None:
    def run():
        try:
            with _lock:
                idx.save(_index_path())
        except Exception as e:
            print(f"[SMART] Error guardando índice: {e}")
    threading.Thread(target=run, daemon=True).start()


# ---------------------------------------------------------------------------
# Seguridad de rutas
# ---------------------------------------------------------------------------
def _safe_rel(rel: str) -> str:
    rel = (rel or "").replace("\\", "/").strip("/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts) or (parts and (":" in parts[0])):
        raise ValueError(f"Ruta no permitida: {rel}")
    return "/".join(parts)


def _safe_name(name: str) -> str:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        raise ValueError(f"Nombre no permitido: {name}")
    return name


def _join(base: str, rel: str) -> str:
    full = os.path.normpath(os.path.join(base, *rel.split("/"))) if rel else os.path.normpath(base)
    if not os.path.normcase(full).startswith(os.path.normcase(os.path.normpath(base))):
        raise ValueError(f"Ruta fuera de la colección: {full}")
    return full


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@bp.route("/api/smart/status")
def smart_status():
    if _state["status"] == "empty":
        _load_or_build_async(force_build=False)
    idx = _state.get("index")
    cfg_ver = str(H["CONFIG"].get("VERSION") or "")
    return jsonify({
        "status": _state["status"],
        "progress": _state["progress"],
        "error": _state["error"],
        "dirty": _state["dirty"],
        "index_version": _state["version"],
        "current_version": cfg_ver,
        "stale_version": bool(_state["version"] and cfg_ver and _state["version"] != cfg_ver),
        "stats": idx.stats() if idx is not None and _state["status"] == "ready" else None,
        "built_at_text": (datetime.fromtimestamp(idx.built_at).strftime("%Y-%m-%d %H:%M")
                          if idx is not None and idx.built_at else None),
    })


@bp.route("/api/smart/rebuild", methods=["POST"])
def smart_rebuild():
    _load_or_build_async(force_build=True)
    return jsonify({"success": True, "status": _state["status"]})


@bp.route("/api/smart/analyze", methods=["POST"])
def smart_analyze():
    idx = _ready_index()
    if idx is None:
        return jsonify({"success": False, "error": "El índice aún no está listo", "status": _state["status"]}), 409
    data = request.get_json() or {}
    src = (data.get("src") or "TEMP").upper()
    stage = H["get_stage_path"](src)
    if not stage or not os.path.isdir(stage):
        return jsonify({"success": False, "error": f"Carpeta {src} no existe"}), 400
    wanted = data.get("files")
    names = sorted(os.listdir(stage), key=str.lower)
    exts = H["tosec_extensions"]
    out = []
    for n in names:
        if wanted and n not in wanted:
            continue
        p = os.path.join(stage, n)
        if not os.path.isfile(p) or os.path.splitext(n)[1].lower() not in exts:
            continue
        r = idx.analyze(n)
        r["size"] = os.path.getsize(p)
        out.append(r)
    summary = {
        "files": len(out),
        "with_replacements": sum(1 for r in out if r["replacements"]),
        "with_additions": sum(1 for r in out if r["additions"]),
        "without_proposals": sum(1 for r in out if not r["replacements"] and not r["additions"]),
    }
    return jsonify({"success": True, "src": src, "results": out, "summary": summary,
                    "targets": {c: [t["label"] for t in H["mirror_targets"]("TOSEC", c)] for c in ("FE", "TS")}})


def _do_copy_actions(actions: List[Dict[str, Any]], source_for) -> Dict[str, Any]:
    """Ejecuta acciones add/replace en LOCAL + NAS.

    source_for(action) -> ruta absoluta del archivo origen.
    """
    idx = _ready_index()
    report: List[str] = []
    ok_ops = err_ops = 0
    done_actions = 0
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    backup_root = os.path.join(H["CONFIG"].get("BACKUP_PATH") or os.path.join(_data_dir(), "Backups"),
                               "sustituidos", stamp)
    log_entries = []

    for a in actions:
        try:
            coll = (a.get("collection") or "").upper()
            if coll not in ("FE", "TS"):
                raise ValueError(f"Colección no válida: {coll}")
            typ = a.get("type")
            rel = _safe_rel(a.get("dir"))
            src = source_for(a)
            new_name = _safe_name(os.path.basename(src))
            old_name = _safe_name(a["old_name"]) if typ == "replace" else None
            if typ == "add_folder":
                if not os.path.isdir(src):
                    raise FileNotFoundError(f"No existe la carpeta de origen: {src}")
            elif not os.path.isfile(src):
                raise FileNotFoundError(f"No existe el origen: {src}")
        except Exception as e:
            err_ops += 1
            report.append(f"✗ {a.get('filename') or a.get('name')}: {e}")
            continue

        action_ok = True
        for t in H["mirror_targets"]("TOSEC", coll):
            label = t["label"]
            try:
                dest_dir = _join(t["base_path"], rel)
                os.makedirs(dest_dir, exist_ok=True)
                dst = os.path.join(dest_dir, new_name)
                if typ == "add_folder":
                    if os.path.isfile(dst):
                        raise FileExistsError(f"ya existe un archivo llamado {new_name}")
                    existed = os.path.isdir(dst)
                    shutil.copytree(src, dst, dirs_exist_ok=True)
                    nfiles = sum(len(fs) for _r, _d, fs in os.walk(src))
                    line = (f"✓ [{label}] {coll} {rel}/{new_name}/  (carpeta, {nfiles} archivos"
                            f"{', fusionada con la que ya había' if existed else ''})")
                    report.append(line)
                    ok_ops += 1
                    continue
                overwritten = os.path.isfile(dst)
                if overwritten:
                    try:
                        os.chmod(dst, 0o666)  # por si es de solo lectura
                    except OSError:
                        pass
                shutil.copy2(src, dst)
                line = f"✓ [{label}] {coll} {rel}/{new_name}" + ("  (sobrescrito)" if overwritten else "")
                if typ == "replace" and old_name and old_name.lower() != new_name.lower():
                    old_path = os.path.join(dest_dir, old_name)
                    if os.path.exists(old_path):
                        if label == "LOCAL":
                            bpath = os.path.join(backup_root, coll, *rel.split("/"), old_name)
                            os.makedirs(os.path.dirname(bpath), exist_ok=True)
                            shutil.copy2(old_path, bpath)
                        os.chmod(old_path, 0o666)
                        os.remove(old_path)
                        line += f"  (sustituye a {old_name})"
                    else:
                        line += f"  (no estaba {old_name})"
                report.append(line)
                ok_ops += 1
            except Exception as e:
                action_ok = False
                err_ops += 1
                report.append(f"✗ [{label}] {coll} {rel}/{new_name} :: {e}")
        if action_ok:
            done_actions += 1
        log_entries.append((new_name, a, action_ok))
        if idx is not None and action_ok:
            try:
                with _lock:
                    if typ == "add_folder":
                        base_rel = f"{rel}/{new_name}" if rel else new_name
                        idx.add_dir(coll, base_rel)
                        for root, dirs, fs in os.walk(src):
                            sub = os.path.relpath(root, src).replace("\\", "/")
                            r_dir = base_rel if sub == "." else f"{base_rel}/{sub}"
                            idx.add_dir(coll, r_dir)
                            for f in fs:
                                if os.path.splitext(f)[1].lower() in sd.SPECTRUM_EXT:
                                    idx.add_entry(coll, r_dir, f)
                    else:
                        idx.add_entry(coll, rel, new_name)
                        if typ == "replace" and old_name:
                            idx.remove_entry(coll, rel, old_name)
            except Exception:
                pass

    log_file = _write_log(log_entries, report)
    if idx is not None and done_actions:
        _save_index_async(idx)
    return {"ok_ops": ok_ops, "err_ops": err_ops, "done_actions": done_actions,
            "report": report, "log_file": log_file,
            "backup_dir": backup_root if os.path.isdir(backup_root) else None}


def _write_log(entries, report) -> str:
    try:
        temp = H["CONFIG"].get("TEMP_PATH")
        if not temp or not os.path.isdir(temp):
            return ""
        name = f"ESPECIALES_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.txt"
        path = os.path.join(temp, name)
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as f:
            if new:
                f.write(f"# Log de destinos especiales\n# Fecha: {datetime.now():%Y-%m-%d %H:%M:%S}\n# {'=' * 60}\n\n")
            for line in report:
                f.write(line + "\n")
            f.write("\n")
        return name
    except Exception as e:
        print(f"[SMART] Error escribiendo log: {e}")
        return ""


@bp.route("/api/smart/execute", methods=["POST"])
def smart_execute():
    if _ready_index() is None:
        return jsonify({"success": False, "error": "El índice aún no está listo"}), 409
    data = request.get_json() or {}
    src = (data.get("src") or "TEMP").upper()
    stage = H["get_stage_path"](src)
    actions = data.get("actions") or []
    if not actions:
        return jsonify({"success": False, "error": "No hay acciones seleccionadas"}), 400

    def source_for(a):
        return os.path.join(stage, _safe_name(a.get("filename")))

    res = _do_copy_actions(actions, source_for)
    return jsonify({"success": res["err_ops"] == 0, **res})


@bp.route("/api/smart/sync")
def smart_sync():
    idx = _ready_index()
    if idx is None:
        return jsonify({"success": False, "error": "El índice aún no está listo", "status": _state["status"]}), 409
    idx.ignore = _read_json(_ignore_path(), {"sync_names": [], "sync_categories": []})
    res = idx.sync_gaps()
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for g in res["gaps"]:
        groups.setdefault(g["fe_category"], []).append(g)
    return jsonify({"success": True, "total": res["total"],
                    "groups": [{"category": c, "ts_category": v[0]["ts_category"], "items": v}
                               for c, v in sorted(groups.items(), key=lambda kv: -len(kv[1]))],
                    "categories_missing_in_ts": res["categories_missing_in_ts"],
                    "ignored": idx.ignore})


@bp.route("/api/smart/sync/execute", methods=["POST"])
def smart_sync_execute():
    if _ready_index() is None:
        return jsonify({"success": False, "error": "El índice aún no está listo"}), 409
    data = request.get_json() or {}
    items = data.get("items") or []
    fe_base = H["get_collection_base_path"]("FE")
    actions = []
    for it in items:
        actions.append({"type": "add", "collection": "TS", "dir": it.get("ts_dir"),
                        "fe_dir": it.get("fe_dir"), "name": it.get("name")})

    def source_for(a):
        return os.path.join(_join(fe_base, _safe_rel(a.get("fe_dir"))), _safe_name(a.get("name")))

    res = _do_copy_actions(actions, source_for)
    return jsonify({"success": res["err_ops"] == 0, **res})


@bp.route("/api/smart/ignore", methods=["POST"])
def smart_ignore():
    data = request.get_json() or {}
    ign = _read_json(_ignore_path(), {"sync_names": [], "sync_categories": []})
    for k in ("sync_names", "sync_categories"):
        add = data.get(k) or []
        rem = data.get("remove_" + k) or []
        cur = [x for x in ign.get(k, []) if x not in rem]
        for x in add:
            if x not in cur:
                cur.append(x)
        ign[k] = cur
    _write_json(_ignore_path(), ign)
    if _state.get("index") is not None:
        _state["index"].ignore = ign
    return jsonify({"success": True, "ignored": ign})


# ---------------------------------------------------------------------------
# COPIA RÁPIDA
# ---------------------------------------------------------------------------
def _prefs_path() -> str:
    return os.path.join(_data_dir(), "quick_prefs.json")


@bp.route("/api/quick/folders")
def quick_folders():
    idx = _ready_index()
    if idx is None:
        if _state["status"] == "empty":
            _load_or_build_async(False)
        return jsonify({"success": False, "status": _state["status"], "error": "El índice de carpetas aún no está listo"}), 409
    with _lock:
        f = idx.folders()
    return jsonify({"success": True, "FE": f["FE"], "TS": f["TS"]})


@bp.route("/api/quick/subdirs")
def quick_subdirs():
    idx = _ready_index()
    if idx is None:
        return jsonify({"success": False, "error": "El índice de carpetas aún no está listo"}), 409
    coll = (request.args.get("coll") or "FE").upper()
    sem = request.args.get("sem") or ""
    with _lock:
        return jsonify({"success": True, "coll": coll, "sem": sem, "items": idx.subdirs(coll, sem)})


@bp.route("/api/quick/files")
def quick_files():
    src = (request.args.get("src") or "TEMP").upper()
    stage = H["get_stage_path"](src)
    if not stage or not os.path.isdir(stage):
        return jsonify({"success": False, "error": f"Carpeta {src} no existe", "files": []})
    exts = H["tosec_extensions"]
    folders, files = [], []
    for n in sorted(os.listdir(stage), key=str.lower):
        p = os.path.join(stage, n)
        if os.path.isdir(p):
            nfiles, size = _folder_stats(p)
            folders.append({"name": n, "type": "folder", "files": nfiles, "size": size})
        elif os.path.isfile(p) and os.path.splitext(n)[1].lower() in exts:
            files.append({"name": n, "type": "file", "size": os.path.getsize(p)})
    return jsonify({"success": True, "src": src, "files": folders + files})


def _folder_stats(path: str):
    n = size = 0
    for root, _d, fs in os.walk(path):
        for f in fs:
            n += 1
            try:
                size += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return n, size


def _main_ext(path: str) -> str:
    """Extensión de juego más frecuente dentro de una carpeta (para elegir TAPs/TZXs...)."""
    from collections import Counter
    c = Counter()
    for _r, _d, fs in os.walk(path):
        for f in fs:
            e = os.path.splitext(f)[1].lower()
            if e in sd.SPECTRUM_EXT:
                c[e] += 1
    return c.most_common(1)[0][0] if c else ""


@bp.route("/api/quick/plan", methods=["POST"])
def quick_plan():
    """assignments: [{filename, dests: [{fe: sem|null, ts: sem|null}]}]"""
    idx = _ready_index()
    if idx is None:
        return jsonify({"success": False, "error": "El índice de carpetas aún no está listo"}), 409
    data = request.get_json() or {}
    stage = H["get_stage_path"]((data.get("src") or "TEMP").upper())
    rows = []
    with _lock:
        for a in data.get("assignments") or []:
            fn = a.get("filename")
            if not fn:
                continue
            fpath = os.path.join(stage, fn) if stage else ""
            is_folder = bool(fpath) and os.path.isdir(fpath)
            main_ext = _main_ext(fpath) if is_folder else ""
            seen = set()
            for d in a.get("dests") or []:
                fe_dir = d.get("fe_dir") or None
                ts_dir = d.get("ts_dir") or None
                if fe_dir and not ts_dir and d.get("fe") and d.get("ts"):
                    ts_dir = idx.ts_dir_for_fe_dir(d["fe"], fe_dir, d["ts"])
                for coll, key, fixed in (("FE", "fe", fe_dir), ("TS", "ts", ts_dir)):
                    sem = d.get(key)
                    if not sem or (coll, sem, fixed) in seen:
                        continue
                    seen.add((coll, sem, fixed))
                    if fixed:
                        fixed = _safe_rel(fixed)
                    if is_folder:
                        r = idx.plan_folder(fn, coll, sem, fixed, main_ext)
                    else:
                        r = idx.plan_file(fn, coll, sem, fixed)
                    r["filename"] = fn
                    rows.append(r)
    return jsonify({"success": True, "rows": rows,
                    "targets": {c: [t["label"] for t in H["mirror_targets"]("TOSEC", c)] for c in ("FE", "TS")}})


@bp.route("/api/quick/prefs", methods=["GET", "POST"])
def quick_prefs():
    prefs = _read_json(_prefs_path(), {"favorites": [], "recents": []})
    if request.method == "POST":
        data = request.get_json() or {}
        for k in ("favorites", "recents"):
            if isinstance(data.get(k), list):
                prefs[k] = data[k][:200 if k == "favorites" else 30]
        _write_json(_prefs_path(), prefs)
    return jsonify({"success": True, **prefs})


def init_smart(app, helpers: Dict[str, Any]) -> None:
    H.update(helpers)
    app.register_blueprint(bp)
