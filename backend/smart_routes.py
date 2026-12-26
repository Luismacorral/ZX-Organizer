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

import hashlib
import json
import os
import re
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
# Huella de la estructura de carpetas (nombres hasta 4 niveles). Si alguien
# renombra, reparte en rangos o crea carpetas por fuera de la aplicación
# (Total Commander, scripts...), la huella cambia y el índice se rehace solo.
# ---------------------------------------------------------------------------
FP_DEPTH = 4


def _structure_fingerprint() -> str:
    h = hashlib.md5()
    for coll, base in sorted(_bases().items()):
        if not base or not os.path.isdir(base):
            continue
        h.update(f"#{coll}\n".encode("utf-8"))
        stack = [("", 0)]
        names = []
        while stack:
            rel, depth = stack.pop()
            try:
                with os.scandir(os.path.join(base, *rel.split("/")) if rel else base) as it:
                    for e in it:
                        if e.is_dir(follow_symlinks=False):
                            r = f"{rel}/{e.name}" if rel else e.name
                            names.append(r.lower())
                            if depth + 1 < FP_DEPTH:
                                stack.append((r, depth + 1))
            except OSError:
                pass
        for n in sorted(names):
            h.update(n.encode("utf-8", "surrogateescape") + b"\n")
    return h.hexdigest()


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
            fp = ""
            try:
                _state["progress"] = "Comprobando si las carpetas han cambiado..."
                t0 = time.time()
                fp = _structure_fingerprint()
                print(f"[SMART] Huella de carpetas en {time.time() - t0:.1f}s")
            except Exception as e:
                print(f"[SMART] No se pudo calcular la huella: {e}")
            same_fp = bool(fp) and meta0.get("fp") == fp
            if not force_build and not same_fp and meta0:
                print("[SMART] Las carpetas han cambiado desde el último índice: se vuelve a leer todo")
            if not force_build and same_fp and os.path.exists(_index_path()) and meta0.get("format") == INDEX_FORMAT:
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
                                       "seconds": round(time.time() - t0, 1), "fp": fp or _structure_fingerprint()})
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


def _do_copy_actions(actions: List[Dict[str, Any]], source_for, log_prefix: str = "ESPECIALES") -> Dict[str, Any]:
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
                n_src, n_dst = os.path.normcase(os.path.abspath(src)), os.path.normcase(os.path.abspath(dst))
                if n_src == n_dst:
                    report.append(f"= [{label}] {coll} {rel}/{new_name}  (es el mismo archivo de origen: no se toca)")
                    ok_ops += 1
                    continue
                if typ == "add_folder" and n_dst.startswith(n_src + os.sep):
                    raise ValueError("no se puede copiar una carpeta dentro de sí misma")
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

    log_file = _write_log(log_entries, report, log_prefix)
    if idx is not None and done_actions:
        _save_index_async(idx)
    return {"ok_ops": ok_ops, "err_ops": err_ops, "done_actions": done_actions,
            "report": report, "log_file": log_file,
            "backup_dir": backup_root if os.path.isdir(backup_root) else None}


def _write_log(entries, report, log_prefix: str = "ESPECIALES") -> str:
    try:
        temp = H["CONFIG"].get("TEMP_PATH")
        if not temp or not os.path.isdir(temp):
            return ""
        name = f"{log_prefix}_{datetime.now().strftime('%Y-%m-%d_%H-%M')}.txt"
        path = os.path.join(temp, name)
        new = not os.path.exists(path)
        with open(path, "a", encoding="utf-8") as f:
            if new:
                f.write(f"# Log de copias ({log_prefix})\n# Fecha: {datetime.now():%Y-%m-%d %H:%M:%S}\n# {'=' * 60}\n\n")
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
    try:
        stage = _src_dir(src, data.get("path") or "")
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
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


def _src_dir(src: str, path: str = "") -> str:
    """Origen de la Copia rápida: TEMP, CONV o cualquier carpeta (src='PATH' + path)."""
    src = (src or "TEMP").upper()
    if src == "PATH":
        p = os.path.normpath((path or "").strip().strip('"'))
        if not p or not os.path.isabs(p) or not os.path.isdir(p):
            raise ValueError(f"La carpeta no existe: {path}")
        return p
    return H["get_stage_path"](src)


def _drives() -> List[str]:
    if os.name != "nt":
        return ["/"]
    import string
    return [f"{d}:\\" for d in string.ascii_uppercase if os.path.exists(f"{d}:\\")]


@bp.route("/api/quick/browse")
def quick_browse():
    """Subcarpetas de una ruta para navegar (sin ruta: unidades y sitios habituales)."""
    path = (request.args.get("path") or "").strip().strip('"')
    if not path:
        places = []
        for label, p in (("TEMP", H["get_stage_path"]("TEMP")), ("CONV", H["get_stage_path"]("CONV")),
                         ("Colección FE", H["get_collection_base_path"]("FE")),
                         ("Colección TS", H["get_collection_base_path"]("TS"))):
            if p and os.path.isdir(p):
                places.append({"label": label, "path": p})
        return jsonify({"success": True, "path": "", "parent": None, "dirs": [],
                        "places": places, "drives": _drives()})
    p = os.path.normpath(path)
    if not os.path.isdir(p):
        return jsonify({"success": False, "error": f"La carpeta no existe: {path}"})
    dirs = []
    try:
        for e in sorted(os.scandir(p), key=lambda e: e.name.lower()):
            try:
                if e.is_dir():
                    dirs.append(e.name)
            except OSError:
                pass
    except OSError as ex:
        return jsonify({"success": False, "error": str(ex)})
    parent = os.path.dirname(p)
    return jsonify({"success": True, "path": p, "parent": parent if parent and parent != p else "", "dirs": dirs})


@bp.route("/api/quick/files")
def quick_files():
    src = (request.args.get("src") or "TEMP").upper()
    try:
        stage = _src_dir(src, request.args.get("path") or "")
    except ValueError as e:
        return jsonify({"success": False, "error": str(e), "files": []})
    if not stage or not os.path.isdir(stage):
        return jsonify({"success": False, "error": f"Carpeta {src} no existe", "files": []})
    exts = H["tosec_extensions"]
    folders, files = [], []
    try:
        names = sorted(os.listdir(stage), key=str.lower)
    except OSError as e:
        return jsonify({"success": False, "error": str(e), "files": []})
    for n in names:
        p = os.path.join(stage, n)
        if os.path.isdir(p):
            if src == "PATH":
                # en carpetas cualquiera no se cuenta todo el árbol (podría ser la colección entera)
                nfiles = None
                try:
                    nfiles = sum(1 for _ in os.scandir(p))
                except OSError:
                    pass
                folders.append({"name": n, "type": "folder", "files": nfiles, "size": None, "shallow": True})
            else:
                nfiles, size = _folder_stats(p)
                folders.append({"name": n, "type": "folder", "files": nfiles, "size": size})
        elif os.path.isfile(p) and os.path.splitext(n)[1].lower() in exts:
            files.append({"name": n, "type": "file", "size": os.path.getsize(p)})
    return jsonify({"success": True, "src": src, "path": stage, "files": folders + files})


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


def _is_range_name(name: str) -> bool:
    if not (sd.is_struct_segment(name) and sd.parse_range(name)):
        return False
    a, b = sd.parse_range(name)
    # "SA-SPA", "MA-MEZ": subrangos de una letra (misma inicial). "BABY-MAN" es una saga, no un rango
    if len(a) >= 2 and len(b) >= 2 and a.isalpha() and b.isalpha() and a[0] != b[0]:
        return False
    return True


def _split_ranges(subs: List[str]) -> List[str]:
    """Rangos de una carpeta SOLO si está repartida de verdad: todas sus subcarpetas son rangos
    (o carpetas aparte como _DISCOS, _READY64, DISCOS, TAPs...). En SAGAS o CLONES, con carpetas
    de juegos como DIG-DUG, no hay reparto aunque algún nombre parezca un rango."""
    ranges = [x for x in subs if _is_range_name(x)]
    if not ranges:
        return []
    for x in subs:
        if x in ranges or x.startswith("_") or x.startswith("."):
            continue
        if sd.is_struct_segment(x) and not sd.parse_range(x):   # TAPs, DISCOS, A, 123...
            continue
        return []
    return sorted(ranges, key=lambda x: sd._natural(x))


def _disk_guard(row: Dict[str, Any]) -> Dict[str, Any]:
    """Última comprobación contra el disco (LOCAL): si la carpeta destino no existe y su
    carpeta madre real está repartida en rangos (123-F, G-O, P-Z...), la nueva carpeta va
    dentro del rango que le toque, aunque el índice esté desactualizado."""
    try:
        d = (row.get("dir") or "").strip("/")
        coll = row.get("collection")
        if not d or coll not in ("FE", "TS") or row.get("status") == "missing":
            return row
        base = H["get_collection_base_path"](coll)
        if not base or not os.path.isdir(base):
            return row
        parts = d.split("/")
        if os.path.isdir(_join(base, d)):
            return row
        # primer tramo que no existe
        i = 0
        while i < len(parts) and os.path.isdir(_join(base, "/".join(parts[: i + 1]))):
            i += 1
        if i >= len(parts) or i == 0:
            return row
        anc, seg = "/".join(parts[:i]), parts[i]
        try:
            subs = [e.name for e in os.scandir(_join(base, anc)) if e.is_dir()]
        except OSError:
            return row
        # ¿existe ya con otro nombre equivalente? ([Q-Z] -> Q-Z, otra mayúscula/minúscula...)
        def _eq(x):
            return re.sub(r"\s+", " ", x.strip().strip("[]").strip()).lower()
        same = next((x for x in subs if _eq(x) == _eq(seg)), None)
        if same and same != seg:
            new_dir = "/".join(parts[:i] + [same] + parts[i + 1:])
            row["dir"] = new_dir
            row["warnings"] = [w for w in (row.get("warnings") or []) if "se creará" not in w and "no existe" not in w]
            row["warnings"] = [w for w in row["warnings"] if not w.startswith(f"ya está en {new_dir}:")]
            row["warnings"].append(f"la carpeta '{seg}' ya no existe: se usa '{same}'")
            return _disk_guard(row) if not os.path.isdir(_join(base, new_dir)) else row
        if _is_range_name(seg):
            return row
        ranges = _split_ranges(subs)
        if not ranges:
            return row
        pick = None
        for r in ranges:   # ¿ya existe dentro de algún rango?
            if os.path.isdir(_join(base, f"{anc}/{r}/{seg}")):
                pick = r
                break
        if pick is None:
            key = sd.sort_key(seg)
            pick = next((r for r in ranges if sd.title_in_range(key, sd.parse_range(r))), ranges[-1])
        new_dir = "/".join([anc, pick, seg] + parts[i + 1:])
        row["dir"] = new_dir
        row["warnings"] = [w for w in (row.get("warnings") or []) if "se creará" not in w and "no existe" not in w]
        row["warnings"].append(f"{anc.rsplit('/', 1)[-1]} está repartida en rangos: va dentro de {pick}")
        ch = list(row.get("choices") or [])
        if new_dir not in ch:
            row["choices"] = [new_dir] + ch
    except Exception as e:
        print(f"[SMART] disk_guard: {e}")
    return row


def _descend_ranges(row: Dict[str, Any], is_folder: bool = False) -> Dict[str, Any]:
    """Si la carpeta destino (que existe) está repartida en subcarpetas de rango y no tiene
    archivos sueltos, el archivo va dentro del rango que le toca (S -> S/SA-SPA)."""
    try:
        d = (row.get("dir") or "").strip("/")
        coll = row.get("collection")
        if not d or coll not in ("FE", "TS") or row.get("status") in ("missing", "overwrite", "replace"):
            return row
        base = H["get_collection_base_path"](coll)
        full = _join(base, d)
        if not os.path.isdir(full):
            return row
        exts = H["tosec_extensions"]
        subs, loose, disks = [], 0, None
        for e in os.scandir(full):
            if e.is_dir():
                subs.append(e.name)
                if e.name.upper() in ("_DISCOS", "DISCOS") and (disks is None or e.name.startswith("_")):
                    disks = e.name
            elif os.path.splitext(e.name)[1].lower() in exts:
                loose += 1
        ranges = _split_ranges(subs)
        if not ranges or loose:
            return row
        fn0 = row.get("filename") or ""
        if not is_folder and disks and os.path.splitext(fn0)[1].lower() in (".dsk", ".trd", ".scl", ".mgt"):
            # los discos van a su carpeta de discos (_DISCOS), no a los rangos
            new_dir = f"{d}/{disks}"
            row["dir"] = new_dir
            row["warnings"] = list(row.get("warnings") or []) + [
                f"{d.rsplit('/', 1)[-1]} está repartida en rangos: los discos van a {disks}"]
            row["choices"] = [new_dir] + [c for c in (row.get("choices") or []) if c != new_dir]
            if os.path.exists(os.path.join(_join(base, new_dir), fn0)):
                row["status"] = "overwrite"
                row["warnings"].append("ya está aquí: se sobrescribe con el nuevo")
            return row
        fn = row.get("filename") or ""
        title = fn if is_folder else (sd.parse_name(fn).get("title") or fn)
        key = sd.sort_key(title)
        pick = next((r for r in ranges if sd.title_in_range(key, sd.parse_range(r))), None)
        if pick is None:
            return row
        new_dir = f"{d}/{pick}"
        row["dir"] = new_dir
        row["warnings"] = [w for w in (row.get("warnings") or [])
                           if "le tocaría" not in w and not (w.startswith(f"ya está en {new_dir}:"))]
        row["warnings"].append(f"{d.rsplit('/', 1)[-1]} está repartida en rangos: va dentro de {pick}")
        ch = [c for c in (row.get("choices") or []) if c != new_dir]
        row["choices"] = [new_dir] + ch
        # ¿ya está ahí? entonces se sobrescribe
        if os.path.exists(os.path.join(_join(base, new_dir), fn)):
            row["status"] = "overwrite"
            row["warnings"].append("ya está aquí: se sobrescribe con el nuevo")
        return _descend_ranges(row, is_folder)
    except Exception as e:
        print(f"[SMART] descend_ranges: {e}")
    return row


def _final_dir(row: Dict[str, Any], is_folder: bool = False) -> Dict[str, Any]:
    row = _descend_ranges(_disk_guard(row), is_folder)
    try:
        if row.get("status") == "add" and not is_folder and row.get("dir") and row.get("collection") in ("FE", "TS"):
            base = H["get_collection_base_path"](row["collection"])
            if os.path.isfile(os.path.join(_join(base, row["dir"]), row.get("filename") or "")):
                row["status"] = "overwrite"
                row["warnings"] = [w for w in (row.get("warnings") or []) if not w.startswith(f"ya está en {row['dir']}:")]
                row["warnings"].append("ya está aquí: se sobrescribe con el nuevo")
    except Exception as e:
        print(f"[SMART] final_dir: {e}")
    return row


@bp.route("/api/quick/plan", methods=["POST"])
def quick_plan():
    """assignments: [{filename, dests: [{fe: sem|null, ts: sem|null}]}]"""
    idx = _ready_index()
    if idx is None:
        return jsonify({"success": False, "error": "El índice de carpetas aún no está listo"}), 409
    data = request.get_json() or {}
    try:
        stage = _src_dir(data.get("src") or "TEMP", data.get("path") or "")
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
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
                    rows.append(_final_dir(r, is_folder))
    return jsonify({"success": True, "rows": rows,
                    "targets": {c: [t["label"] for t in H["mirror_targets"]("TOSEC", c)] for c in ("FE", "TS")}})


@bp.route("/api/quick/prefs", methods=["GET", "POST"])
def quick_prefs():
    prefs = _read_json(_prefs_path(), {"favorites": [], "recents": [], "paths": []})
    if request.method == "POST":
        data = request.get_json() or {}
        for k, lim in (("favorites", 200), ("recents", 30), ("paths", 15)):
            if isinstance(data.get(k), list):
                prefs[k] = data[k][:lim]
        _write_json(_prefs_path(), prefs)
    return jsonify({"success": True, **prefs})


# ---------------------------------------------------------------------------
# BUSCADOR: buscar en la colección por autor, año, etiquetas... y copiar a destinos
# ---------------------------------------------------------------------------
import finder as fnd  # noqa: E402

_fstate: Dict[str, Any] = {"cat": None, "status": "empty", "error": None, "progress": ""}


def _catalog_path() -> str:
    return os.path.join(_data_dir(), "finder_catalog.json.gz")


def _catalog_async(force: bool = False) -> None:
    with _lock:
        if _fstate["status"] in ("loading", "building"):
            return
        _fstate.update(status="building" if force else "loading", error=None)

    def run():
        try:
            cat = fnd.Catalog()
            if not force and os.path.exists(_catalog_path()):
                _fstate["progress"] = "Cargando el catálogo guardado..."
                if cat.load(_catalog_path()):
                    _fstate.update(cat=cat, status="ready", progress="")
                    return
            _fstate["status"] = "building"
            _fstate["progress"] = "Leyendo ALFABETO TOSEC (FE) y 00 CARPETAS (TS)... la primera vez tarda un poco"
            t0 = time.time()
            cat.build(_bases())
            cat.save(_catalog_path())
            _fstate.update(cat=cat, status="ready", progress="")
            print(f"[BUSCADOR] Catálogo en {time.time() - t0:.1f}s: {cat.stats()}")
        except Exception as e:
            traceback.print_exc()
            _fstate.update(status="error", error=str(e), progress="")

    threading.Thread(target=run, daemon=True).start()


@bp.route("/api/finder/status")
def finder_status():
    if _fstate["status"] == "empty":
        _catalog_async(False)
    if _state["status"] == "empty":
        _load_or_build_async(False)
    cat = _fstate.get("cat")
    return jsonify({
        "status": _fstate["status"], "progress": _fstate["progress"], "error": _fstate["error"],
        "stats": cat.stats() if cat is not None and _fstate["status"] == "ready" else None,
        "built_at_text": (datetime.fromtimestamp(cat.built_at).strftime("%Y-%m-%d %H:%M")
                          if cat is not None and cat.built_at else None),
        "folders_status": _state["status"],
    })


@bp.route("/api/finder/rebuild", methods=["POST"])
def finder_rebuild():
    _catalog_async(True)
    _load_or_build_async(True)   # también las carpetas destino
    return jsonify({"success": True})


@bp.route("/api/finder/search", methods=["POST"])
def finder_search():
    cat = _fstate.get("cat")
    if _fstate["status"] != "ready" or cat is None:
        return jsonify({"success": False, "error": "El catálogo aún no está listo"}), 409
    q = request.get_json() or {}
    limit = int(q.get("limit") or 3000)
    return jsonify({"success": True, **cat.search(q, limit=min(limit, 10000))})


@bp.route("/api/finder/authors")
def finder_authors():
    cat = _fstate.get("cat")
    if _fstate["status"] != "ready" or cat is None:
        return jsonify({"success": False, "items": []})
    return jsonify({"success": True, "items": cat.suggest_authors(request.args.get("q") or "")})


@bp.route("/api/finder/plan", methods=["POST"])
def finder_plan():
    """files: [nombres]; dests: [{fe, ts, fe_dir?, ts_dir?}] -> filas por archivo y destino."""
    cat, idx = _fstate.get("cat"), _ready_index()
    if cat is None or idx is None:
        return jsonify({"success": False, "error": "El catálogo o las carpetas aún no están listos"}), 409
    data = request.get_json() or {}
    rows = []
    with _lock:
        for fn in data.get("files") or []:
            it = cat.lookup(fn)
            if not it:
                continue
            seen = set()
            for d in data.get("dests") or []:
                fe_dir = d.get("fe_dir") or None
                ts_dir = d.get("ts_dir") or None
                if fe_dir and not ts_dir and d.get("fe") and d.get("ts"):
                    ts_dir = idx.ts_dir_for_fe_dir(d["fe"], fe_dir, d["ts"])
                for coll, key, fixed in (("FE", "fe", fe_dir), ("TS", "ts", ts_dir)):
                    sem = d.get(key)
                    if not sem or (coll, sem, fixed) in seen:
                        continue
                    seen.add((coll, sem, fixed))
                    other = "TS" if coll == "FE" else "FE"
                    r = idx.plan_file(it["n"], coll, sem, _safe_rel(fixed) if fixed else None)
                    r["filename"] = it["n"]
                    if not it.get(coll.lower()):
                        # No está en esta colección: se puede copiar igualmente desde la otra
                        r["from_other"] = other
                        r["unchecked"] = True
                        r["warnings"] = [f"este archivo no está en la colección {coll}: si lo marcas, se copia el de {other}"] + list(r.get("warnings") or [])
                    rows.append(_final_dir(r))
    return jsonify({"success": True, "rows": rows,
                    "targets": {c: [t["label"] for t in H["mirror_targets"]("TOSEC", c)] for c in ("FE", "TS")}})


@bp.route("/api/finder/execute", methods=["POST"])
def finder_execute():
    cat = _fstate.get("cat")
    if cat is None or _ready_index() is None:
        return jsonify({"success": False, "error": "El catálogo o las carpetas aún no están listos"}), 409
    actions = (request.get_json() or {}).get("actions") or []
    if not actions:
        return jsonify({"success": False, "error": "No hay copias seleccionadas"}), 400

    def source_for(a):
        coll = (a.get("collection") or "").upper()
        it = cat.lookup(_safe_name(a.get("filename")))
        rel = it.get(coll.lower()) if it else None
        if not rel and it:
            coll = "TS" if coll == "FE" else "FE"
            rel = it.get(coll.lower())
        if not rel:
            raise FileNotFoundError(f"{a.get('filename')} no está en la colección {coll}")
        return os.path.join(_join(H["get_collection_base_path"](coll), _safe_rel(rel)), it["n"])

    res = _do_copy_actions(actions, source_for, "BUSCADOR")
    return jsonify({"success": res["err_ops"] == 0, **res})


def init_smart(app, helpers: Dict[str, Any]) -> None:
    H.update(helpers)
    app.register_blueprint(bp)
