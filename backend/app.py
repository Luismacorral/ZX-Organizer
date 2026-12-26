import sys as _sys
# Que los mensajes con emojis/acentos no tumben el servidor si la salida va a un archivo o a pythonw
for _s in (_sys.stdout, _sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
from flask import Flask, jsonify, send_from_directory, request, Response
from flask_cors import CORS
from urllib.parse import quote
import os
import sys
from pathlib import Path
import json
import re
from typing import Optional, Tuple, List, Dict, Any
import csv
import subprocess
import platform
import base64
import shutil
import zlib
import threading
import time
import threading
from datetime import datetime
import stat
from scanner import DirectoryScanner

# Directorios runtime / frontend (soporta PyInstaller)
def _get_asset_dir() -> Path:
    """Carpeta base para assets.

    - En PyInstaller: sys._MEIPASS apunta al directorio donde PyInstaller deja los datos (onefile y onedir).
    - En modo script: carpeta del propio app.py (backend/).
    """
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    return Path(__file__).resolve().parent

ASSET_DIR = _get_asset_dir()

def _detect_frontend_dir() -> Path:
    """Detecta dónde está el frontend (index.html)."""
    candidates = [
        ASSET_DIR / "build",                                 # backend/build o empaquetado (--add-data "build;build")
        Path(__file__).resolve().parent / "build",            # dev
        Path(__file__).resolve().parent.parent / "frontend" / "build",
        Path(__file__).resolve().parent.parent / "frontend",
    ]
    for c in candidates:
        if (c / "index.html").exists():
            return c
    return candidates[0]

FRONTEND_DIR = _detect_frontend_dir()

app = Flask(__name__)
# Solo la propia aplicación (abierta en este PC) puede llamar al servidor; otras webs, no.
CORS(app, origins=[r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$"])

# Marcador de versión para verificar que el backend cargado incluye fixes recientes.
FEATURE_FLAGS = {
    "substitute": "rename-delete-v3-preserve-case",
    "staging": "conv-as-staging-v1",
    "smart": "copia-rapida-v3",
    "finder": "buscador-v1",
    "news": "novedades-v1",
    "vtrd": "vtrd-v1",
}
# =========================
# VERSIONING (ROOT + VERSION)
# =========================

_VERSION_RE = re.compile(r"^\d+(?:\.\d+)+$")
_VERSIONED_DIR_RE = re.compile(
    r"^ZX_v(?P<version>\d+(?:\.\d+)*)_(?P<collection>FE|TS)$",
    re.IGNORECASE,
)
_TS_TOSEC_DIR_RE = re.compile(r"^TOSEC_v(?P<version>\d+(?:\.\d+)*)$", re.IGNORECASE)


def _parse_ver(ver: str) -> Optional[Tuple[int, ...]]:
    value = (ver or "").strip()
    if not _VERSION_RE.fullmatch(value):
        return None
    try:
        return tuple(int(part) for part in value.split("."))
    except ValueError:
        return None


def _ver_key(ver: str) -> Tuple[int, ...]:
    pv = _parse_ver(ver)
    return pv if pv else (0,)


def _ver_gt(a: str, b: str) -> bool:
    return _ver_key(a) > _ver_key(b)


def _extract_ver_from_dirname(name: str) -> Optional[str]:
    """Extrae la versión de ZX_vXX.X_FE o ZX_vXX.X_TS."""
    m = _VERSIONED_DIR_RE.fullmatch(name or "")
    return m.group("version") if m else None


def _find_child_case_insensitive(parent: str, expected_name: str) -> Optional[str]:
    """Devuelve la ruta real de un hijo, respetando las mayúsculas existentes."""
    if not parent or not os.path.isdir(parent):
        return None
    expected = (expected_name or "").casefold()
    try:
        for name in os.listdir(parent):
            if name.casefold() == expected:
                path = os.path.join(parent, name)
                if os.path.isdir(path):
                    return path
    except OSError:
        return None
    return None


def _discover_version_layouts(root: str) -> Dict[str, Dict[str, Optional[str]]]:
    """Detecta versiones utilizables por la estructura local real.

    Una versión es válida cuando existen simultáneamente:
      ZX_v<versión>_FE
      ZX_v<versión>_TS/TOSEC_v<versión>

    UPDATES_TOSEC es opcional: su ausencia no debe bloquear FE/TS.
    """
    root = (root or r"C:\ZX\TOSEC").rstrip("\\/")
    if not os.path.isdir(root):
        return {}

    fe_dirs: Dict[str, str] = {}
    ts_dirs: Dict[str, str] = {}

    try:
        for name in os.listdir(root):
            full_path = os.path.join(root, name)
            if not os.path.isdir(full_path):
                continue
            m = _VERSIONED_DIR_RE.fullmatch(name)
            if not m:
                continue
            ver = m.group("version")
            collection = m.group("collection").upper()
            if collection == "FE":
                fe_dirs[ver] = full_path
            else:
                ts_dirs[ver] = full_path
    except OSError:
        return {}

    updates_root = os.path.join(root, "UPDATES_TOSEC")
    layouts: Dict[str, Dict[str, Optional[str]]] = {}

    for ver in set(fe_dirs) & set(ts_dirs):
        ts_tosec = _find_child_case_insensitive(ts_dirs[ver], f"TOSEC_v{ver}")
        if not ts_tosec:
            continue

        upd_fe = _find_child_case_insensitive(updates_root, f"ZX_v{ver}_FE")
        upd_ts_root = _find_child_case_insensitive(updates_root, f"ZX_v{ver}_TS")
        upd_ts_tosec = (
            _find_child_case_insensitive(upd_ts_root, f"TOSEC_v{ver}")
            if upd_ts_root
            else None
        )

        layouts[ver] = {
            "FE_PATH": fe_dirs[ver],
            "TS_PATH": ts_dirs[ver],
            "TS_TOSEC_PATH": ts_tosec,
            "TS_TOSEC_SUBPATH": os.path.basename(ts_tosec),
            "UPDATES_FE_PATH": upd_fe,
            "UPDATES_TS_PATH": upd_ts_tosec,
        }

    return layouts


def _derive_paths(root: str, ver: str) -> Dict[str, str]:
    root = (root or r"C:\ZX\TOSEC").rstrip("\\/")
    return {
        "FE_PATH": os.path.join(root, f"ZX_v{ver}_FE"),
        "TS_PATH": os.path.join(root, f"ZX_v{ver}_TS"),
        "TS_TOSEC_SUBPATH": f"TOSEC_v{ver}",
        "UPDATES_TOSEC_PATH": os.path.join(root, "UPDATES_TOSEC"),
        "TEMP_PATH": os.path.join(root, "TEMP"),
        "BACKUP_PATH": os.path.join(root, "Backups"),
        "CONV_PATH": os.path.join(root, "CONV"),
        "CONV_UTILS_PATH": os.path.join(root, "CONV", "utils"),
        "Z80TO_EXE": os.path.join(root, "CONV", "utils", "z80to.exe"),
    }


def _required_paths(root: str, ver: str) -> Dict[str, str]:
    """Rutas principales requeridas. UPDATES_TOSEC se informa aparte."""
    root = (root or r"C:\ZX\TOSEC").rstrip("\\/")
    return {
        "tosec_fe": os.path.join(root, f"ZX_v{ver}_FE"),
        "tosec_ts": os.path.join(root, f"ZX_v{ver}_TS", f"TOSEC_v{ver}"),
    }


def _optional_update_paths(root: str, ver: str) -> Dict[str, str]:
    root = (root or r"C:\ZX\TOSEC").rstrip("\\/")
    return {
        "upd_fe": os.path.join(root, "UPDATES_TOSEC", f"ZX_v{ver}_FE"),
        "upd_ts": os.path.join(root, "UPDATES_TOSEC", f"ZX_v{ver}_TS", f"TOSEC_v{ver}"),
    }


def _valid_version_in_tree(root: str, ver: str) -> bool:
    return ver in _discover_version_layouts(root)


def _detect_versions(root: str) -> List[str]:
    """Devuelve versiones válidas de FE+TS, sin exigir UPDATES_TOSEC."""
    versions = list(_discover_version_layouts(root).keys())
    versions.sort(key=_ver_key)
    return versions

def _settings_path() -> str:
    # Persistencia simple (Windows-friendly). Si falla, no rompe nada.
    base = os.getenv("APPDATA") or os.getenv("LOCALAPPDATA") or str(Path.home())
    p = Path(base) / "ZXOrganizer"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return str(p / "config.json")

def _load_settings() -> Dict[str, Any]:
    fp = _settings_path()
    try:
        if os.path.exists(fp):
            with open(fp, "r", encoding="utf-8") as f:
                return json.load(f) or {}
    except Exception:
        pass
    return {}

def _save_settings(data: Dict[str, Any]) -> None:
    fp = _settings_path()
    try:
        with open(fp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def get_version_status() -> Dict[str, Any]:
    root = CONFIG.get("ROOT_PATH", r"C:\ZX\TOSEC")
    ver = str(CONFIG.get("VERSION", "") or "").strip()

    configured_paths = {
        "tosec_fe": CONFIG.get("FE_PATH", ""),
        "tosec_ts": os.path.join(
            CONFIG.get("TS_PATH", ""),
            CONFIG.get("TS_TOSEC_SUBPATH", ""),
        ),
    }
    missing = [k for k, path in configured_paths.items() if not path or not os.path.isdir(path)]

    layouts = _discover_version_layouts(root)
    versions = sorted(layouts.keys(), key=_ver_key)
    detected = versions[-1] if versions else None
    detected_layout = layouts.get(detected, {}) if detected else {}

    optional_updates = _optional_update_paths(root, ver) if _parse_ver(ver) else {}
    missing_updates = [k for k, path in optional_updates.items() if not os.path.isdir(path)]

    suggest = bool(detected and (_parse_ver(ver) is None or _ver_gt(detected, ver)))
    paths_ok = len(missing) == 0

    return {
        "root": root,
        "configured_version": ver,
        "paths_ok": paths_ok,
        "missing": missing,
        "required_paths": configured_paths,
        "updates_optional": True,
        "missing_updates": missing_updates,
        "optional_update_paths": optional_updates,
        "available_versions": versions,
        "detected_latest_version": detected,
        "detected_paths": detected_layout,
        "suggest_update": suggest,
        "auto_apply": bool(CONFIG.get("AUTO_APPLY_VERSION", False)),
    }


def apply_version(ver: str, persist: bool = True, auto_apply_flag: Optional[bool] = None) -> Dict[str, Any]:
    root = CONFIG.get("ROOT_PATH", r"C:\ZX\TOSEC")
    if _parse_ver(ver) is None:
        return {"ok": False, "error": f"Versión inválida: {ver}"}

    layout = _discover_version_layouts(root).get(ver)
    if not layout:
        return {
            "ok": False,
            "error": (
                f"No existe una estructura FE+TS válida para v{ver}. "
                f"Se espera ZX_v{ver}_FE y ZX_v{ver}_TS\\TOSEC_v{ver}"
            ),
        }

    CONFIG["VERSION"] = ver

    # Usar las rutas reales detectadas, no reconstruirlas con una versión antigua.
    if "ZX_FE_PATH" not in os.environ:
        CONFIG["FE_PATH"] = str(layout["FE_PATH"])
    if "ZX_TS_PATH" not in os.environ:
        CONFIG["TS_PATH"] = str(layout["TS_PATH"])
    if "ZX_TS_TOSEC_SUBPATH" not in os.environ:
        CONFIG["TS_TOSEC_SUBPATH"] = str(layout["TS_TOSEC_SUBPATH"])

    # Rutas no versionadas bajo la raíz principal.
    derived = _derive_paths(root, ver)
    if "ZX_UPDATES_TOSEC_PATH" not in os.environ:
        CONFIG["UPDATES_TOSEC_PATH"] = derived["UPDATES_TOSEC_PATH"]
    if "ZX_TEMP_PATH" not in os.environ:
        CONFIG["TEMP_PATH"] = derived["TEMP_PATH"]
    if "ZX_BACKUP_PATH" not in os.environ:
        CONFIG["BACKUP_PATH"] = derived["BACKUP_PATH"]
    if "ZX_CONV_PATH" not in os.environ:
        CONFIG["CONV_PATH"] = derived["CONV_PATH"]
    if "ZX_CONV_UTILS_PATH" not in os.environ:
        CONFIG["CONV_UTILS_PATH"] = derived["CONV_UTILS_PATH"]
    if "ZX_Z80TO_EXE" not in os.environ:
        CONFIG["Z80TO_EXE"] = derived["Z80TO_EXE"]

    if auto_apply_flag is not None:
        CONFIG["AUTO_APPLY_VERSION"] = bool(auto_apply_flag)

    if persist:
        cur = _load_settings()
        cur["root"] = root
        cur["version"] = ver
        cur["auto_apply_version"] = bool(CONFIG.get("AUTO_APPLY_VERSION", False))
        _save_settings(cur)

    return {
        "ok": True,
        "version": ver,
        "paths": {
            "FE_PATH": CONFIG.get("FE_PATH"),
            "TS_PATH": CONFIG.get("TS_PATH"),
            "TS_TOSEC_SUBPATH": CONFIG.get("TS_TOSEC_SUBPATH"),
            "UPDATES_TOSEC_PATH": CONFIG.get("UPDATES_TOSEC_PATH"),
        },
    }

# Configuración - usa variables de entorno si están disponibles, sino valores por defecto
_settings = _load_settings()

# Root (prioridad): ZX_ROOT (env) -> config.json -> inferir desde ZX_FE_PATH/ZX_TS_PATH -> default
_root_env = os.environ.get("ZX_ROOT")
_fe_env = os.environ.get("ZX_FE_PATH")
_ts_env = os.environ.get("ZX_TS_PATH")

ROOT_DEFAULT = _root_env or _settings.get("root")
if not ROOT_DEFAULT:
    if _fe_env:
        ROOT_DEFAULT = os.path.dirname(_fe_env.rstrip("/\\"))
    elif _ts_env:
        ROOT_DEFAULT = os.path.dirname(_ts_env.rstrip("/\\"))
    else:
        ROOT_DEFAULT = r"C:\ZX\TOSEC"

# Version (prioridad): ZX_VERSION -> rutas env -> versión guardada válida -> detección -> fallback.
_inferred_env_version = None
if _fe_env:
    _inferred_env_version = _extract_ver_from_dirname(os.path.basename(_fe_env.rstrip("/\\")))
if not _inferred_env_version and _ts_env:
    _inferred_env_version = _extract_ver_from_dirname(os.path.basename(_ts_env.rstrip("/\\")))

_detected_at_startup = _detect_versions(ROOT_DEFAULT)
_detected_latest_at_startup = _detected_at_startup[-1] if _detected_at_startup else None
_saved_version = str(_settings.get("version") or "").strip()
_saved_version_valid = bool(_saved_version and _valid_version_in_tree(ROOT_DEFAULT, _saved_version))

VER_DEFAULT = (
    os.environ.get("ZX_VERSION")
    or _inferred_env_version
    or (_saved_version if _saved_version_valid else None)
    or _detected_latest_at_startup
    or _saved_version
    or "41.1"
)

# Derivar defaults desde root+version
_d0 = _derive_paths(ROOT_DEFAULT, VER_DEFAULT)

CONFIG = {
    "ROOT_PATH": ROOT_DEFAULT,
    "VERSION": VER_DEFAULT,
    "AUTO_APPLY_VERSION": bool(_settings.get("auto_apply_version", False)),

    "FE_PATH": os.environ.get("ZX_FE_PATH", _d0["FE_PATH"]),
    "TS_PATH": os.environ.get("ZX_TS_PATH", _d0["TS_PATH"]),
    "TEMP_PATH": os.environ.get("ZX_TEMP_PATH", _d0["TEMP_PATH"]),
    "TS_TOSEC_SUBPATH": os.environ.get("ZX_TS_TOSEC_SUBPATH", _d0["TS_TOSEC_SUBPATH"]),
    "BACKUP_PATH": os.environ.get("ZX_BACKUP_PATH", _d0["BACKUP_PATH"]),
    "UPDATES_TOSEC_PATH": os.environ.get("ZX_UPDATES_TOSEC_PATH", _d0["UPDATES_TOSEC_PATH"]),
    "CONV_PATH": os.environ.get("ZX_CONV_PATH", _d0["CONV_PATH"]),
    "CONV_UTILS_PATH": os.environ.get("ZX_CONV_UTILS_PATH", _d0["CONV_UTILS_PATH"]),
    "Z80TO_EXE": os.environ.get("ZX_Z80TO_EXE", _d0["Z80TO_EXE"]),
}

_version_refresh_lock = threading.RLock()


def ensure_current_version_paths(persist: bool = True) -> bool:
    """Revalida FE/TS y adopta automáticamente la versión real si fueron renombradas.

    Se ejecuta al arrancar y antes de cada llamada API. Las variables de entorno
    explícitas se respetan y no se sobrescriben.
    """
    explicit_override = any(
        key in os.environ
        for key in ("ZX_VERSION", "ZX_FE_PATH", "ZX_TS_PATH", "ZX_TS_TOSEC_SUBPATH")
    )
    if explicit_override:
        return False

    with _version_refresh_lock:
        current_fe = CONFIG.get("FE_PATH", "")
        current_ts = os.path.join(
            CONFIG.get("TS_PATH", ""),
            CONFIG.get("TS_TOSEC_SUBPATH", ""),
        )
        current_ok = bool(os.path.isdir(current_fe) and os.path.isdir(current_ts))

        versions = _detect_versions(CONFIG.get("ROOT_PATH", r"C:\ZX\TOSEC"))
        if not versions:
            return False

        detected = versions[-1]
        configured = str(CONFIG.get("VERSION") or "").strip()

        should_apply = not current_ok
        if CONFIG.get("AUTO_APPLY_VERSION") and (
            _parse_ver(configured) is None or _ver_gt(detected, configured)
        ):
            should_apply = True

        if not should_apply:
            return False

        result = apply_version(detected, persist=persist)
        return bool(result.get("ok"))


# Si las carpetas se han renombrado desde la última ejecución, corregir la
# configuración incluso aunque el modo auto no estuviera activado.
try:
    ensure_current_version_paths(persist=True)
except Exception as exc:
    print(f"[VERSION] No se pudo refrescar la versión al arrancar: {exc}")

cache = {'FE': None, 'TS': None, 'TEMP': None, 'CONV': None, 'stats': None}
scanner = DirectoryScanner(CONFIG)


@app.before_request
def _refresh_version_before_api_request():
    """Permite renombrar las carpetas sin reiniciar el backend."""
    if not request.path.startswith('/api/'):
        return None
    try:
        if ensure_current_version_paths(persist=True):
            for key in list(cache.keys()):
                cache[key] = None
    except Exception as exc:
        print(f"[VERSION] Error refrescando rutas: {exc}")
    return None

# Estado global para compresión
compress_status = {'running': False, 'progress': '', 'percent': 0, 'done': False, 'error': None}
compress_cancel_flag = False
compress_process = None

def get_collection_base_path(collection):
    if collection == 'FE':
        return CONFIG['FE_PATH']
    elif collection == 'TS':
        return os.path.join(CONFIG['TS_PATH'], CONFIG['TS_TOSEC_SUBPATH'])
    elif collection == 'TEMP':
        return CONFIG['TEMP_PATH']
    elif collection == 'UPD':
        return CONFIG.get('UPDATES_TOSEC_PATH', r'C:\ZX\UPDATES_TOSEC')
    elif collection == 'CONV':
        return CONFIG.get('CONV_PATH', r'C:\ZX\TOSEC\CONV')
    return None

def get_stage_path(src_name: str) -> str:
    """Carpeta staging: TEMP o CONV"""
    s = (src_name or 'TEMP').upper()
    if s == 'CONV':
        return CONFIG.get('CONV_PATH', r'C:\ZX\TOSEC\CONV')
    return CONFIG.get('TEMP_PATH', r'C:\ZX\TOSEC\TEMP')


# =========================
# MIRRORS (LOCAL + NAS)
# =========================
def _parse_mirror_bases_from_env() -> List[Dict[str, str]]:
    """
    Lee ZX_MIRROR_BASES (opcional): lista separada por ';' de rutas base.
    Ejemplo:
      ZX_MIRROR_BASES=\\\\Nasflk01\\retro\\TOSEC-ZX;\\\\Nasflk01\\SSDEXT01\\TOSEC-ZX
    """
    raw = (os.environ.get("ZX_MIRROR_BASES") or "").strip()
    if not raw:
        return []
    out: List[Dict[str, str]] = []
    parts = [p.strip() for p in raw.split(";") if p.strip()]
    for i, p in enumerate(parts, 1):
        out.append({"label": f"MIRROR{i}", "root": p})
    return out

_DEFAULT_MIRROR_BASES: List[Dict[str, str]] = _parse_mirror_bases_from_env() or [
    {"label": "NAS_RETRO", "root": r"\\Nasflk01\retro\TOSEC-ZX"},
    {"label": "NAS_SSDEXT01", "root": r"\\Nasflk01\SSDEXT01\TOSEC-ZX"},
]

def _norm_subpath(p: str) -> str:
    return str(p or "").replace("/", os.sep).replace("\\", os.sep)

import versiones as _versiones


def _mirror_targets(mode: str, collection: str) -> List[Dict[str, str]]:
    """
    mode:
      - 'TOSEC' => copiar a FE/TS (rutas normales)
      - 'UPD'   => copiar a UPDATES_TOSEC
    collection: FE / TS
    Devuelve [{label, base_path}] incluyendo LOCAL siempre.
    """
    coll = (collection or "").upper()
    mode_u = (mode or "TOSEC").upper()
    ver = CONFIG.get("VERSION", "")
    ts_sub = CONFIG.get("TS_TOSEC_SUBPATH", "")

    out: List[Dict[str, str]] = []

    # LOCAL
    if mode_u == "TOSEC":
        out.append({"label": "LOCAL", "base_path": get_collection_base_path(coll)})
    else:  # UPD
        upd_root = CONFIG.get("UPDATES_TOSEC_PATH", r"C:\ZX\TOSEC\UPDATES_TOSEC")
        if coll == "FE":
            out.append({"label": "LOCAL", "base_path": os.path.join(upd_root, f"ZX_v{ver}_FE")})
        else:
            out.append({"label": "LOCAL", "base_path": os.path.join(upd_root, f"ZX_v{ver}_TS", ts_sub)})

    # MIRRORS
    for m in (_DEFAULT_MIRROR_BASES or []):
        root = (m.get("root") or "").strip()
        if not root:
            continue
        label = (m.get("label") or "MIRROR").strip()

        if mode_u == "TOSEC":
            base = os.path.join(root, f"ZX_v{ver}_{coll}")
            if coll == "TS" and ts_sub:
                base = os.path.join(base, ts_sub)
            # si en la copia la carpeta aún tiene otra versión en el nombre, usar la que haya
            if not os.path.isdir(base):
                base = _versiones.resolve(root, coll, ver) or base
        else:
            base = os.path.join(root, "UPDATES_TOSEC", f"ZX_v{ver}_{coll}")
            if coll == "TS" and ts_sub:
                base = os.path.join(base, ts_sub)
            if not os.path.isdir(base):
                base = _versiones.resolve(os.path.join(root, "UPDATES_TOSEC"), coll, ver) or base

        out.append({"label": label, "base_path": base})

    # Dedupe
    seen = set()
    out2: List[Dict[str, str]] = []
    for t in out:
        bp = t.get("base_path") or ""
        if not bp:
            continue
        k = os.path.normpath(bp).lower()
        if k in seen:
            continue
        seen.add(k)
        out2.append(t)

    return out2

def _build_destinations_full(mode: str, collection: str, dest_subpaths: List[str]) -> List[str]:
    """Devuelve lista de destinos completos (con etiqueta) para mostrar en preview."""
    targets = _mirror_targets(mode, collection)
    res: List[str] = []
    for sp in (dest_subpaths or []):
        spn = _norm_subpath(sp)
        for t in targets:
            full_dest = os.path.join(t["base_path"], spn)
            res.append(f"[{t['label']}] {full_dest}")
    return res

def _copy_to_all_targets(source_file: str, mode: str, collection: str, dest_subpaths: List[str]) -> Dict[str, Any]:
    """
    Copia source_file a TODOS los targets (LOCAL + mirrors) para cada dest_subpath.
    Devuelve: {ok_ops, total_ops, copy_report(list[str]), ok_lines(list[str]), err_lines(list[str])}
    """
    targets = _mirror_targets(mode, collection)
    total_ops = 0
    ok_ops = 0
    copy_report: List[str] = []
    ok_lines: List[str] = []
    err_lines: List[str] = []

    for sp in (dest_subpaths or []):
        spn = _norm_subpath(sp)
        for t in targets:
            total_ops += 1
            full_dest = os.path.join(t["base_path"], spn)
            try:
                os.makedirs(os.path.dirname(full_dest), exist_ok=True)
                shutil.copy2(source_file, full_dest)
                line = f"✓ [{t['label']}] {full_dest}"
                copy_report.append(line)
                ok_lines.append(line)
                ok_ops += 1
            except Exception as e:
                line = f"✗ [{t['label']}] {full_dest} :: {e}"
                copy_report.append(line)
                err_lines.append(line)

    return {
        "ok_ops": ok_ops,
        "total_ops": total_ops,
        "copy_report": copy_report,
        "ok_lines": ok_lines,
        "err_lines": err_lines,
        "targets": targets,
    }


# =========================
# FIX: HOMEBREW year bucket (01 AÑOS/1994-20XX HOMEBREW)
# =========================
_HOMEBREW_PREFIX = "01 AÑOS/1994-20XX HOMEBREW/"

def _homebrew_bucket_for_year(year: int) -> Optional[str]:
    if 1994 <= year <= 1999:
        return "1994-1999"
    if 2000 <= year <= 2009:
        return "2000-2009"
    if 2010 <= year <= 2019:
        return "2010-2019"
    if 2020 <= year <= 2029:
        return "2020-2029"
    # futuro: por si apareciesen años >2029
    if year >= 2030:
        d0 = (year // 10) * 10
        return f"{d0}-{d0 + 9}"
    return None

def _extract_year_from_tosec_info(tosec_info: Dict[str, Any], filename: str = "") -> Optional[int]:
    """Intenta obtener el año desde tosec_info (preferente) o desde el nombre del archivo."""
    try:
        if isinstance(tosec_info, dict):
            for k in ("year", "anio", "año", "Año", "Year"):
                v = tosec_info.get(k)
                if v is None:
                    continue
                if isinstance(v, int):
                    return v
                v = str(v).strip()
                if v.isdigit() and len(v) == 4:
                    return int(v)
        if filename:
            m = re.search(r"\((\d{4})\)", filename)
            if m:
                return int(m.group(1))
    except Exception:
        pass
    return None

def _fix_homebrew_year_bucket_in_subpath(subpath: str, year: Optional[int]) -> str:
    """Corrige el segmento de rango bajo '01 AÑOS/1994-20XX HOMEBREW/'.

    Bug observado:
      01 AÑOS/1994-20XX HOMEBREW/1990-1999/<YYYY>/...  (NO existe)

    Debe ser:
      01 AÑOS/1994-20XX HOMEBREW/<bucket>/<YYYY>/...
    """
    if not subpath or year is None:
        return subpath

    s = str(subpath).replace("\\", "/")
    if not s.startswith(_HOMEBREW_PREFIX):
        return subpath

    bucket = _homebrew_bucket_for_year(year)
    if not bucket:
        return subpath

    rest = s[len(_HOMEBREW_PREFIX):]
    if rest.startswith(bucket + "/"):
        return s

    # Reemplazar el primer segmento si es un rango tipo 1990-1999/
    rest2 = re.sub(r"^\d{4}-\d{4}/", bucket + "/", rest)
    if rest2 == rest:
        # Si el siguiente segmento es un año (1995/...), insertar bucket
        if re.match(r"^\d{4}/", rest):
            rest2 = bucket + "/" + rest
        else:
            rest2 = bucket + "/" + rest

    return _HOMEBREW_PREFIX + rest2

def _fix_suggested_paths_homebrew(tosec_info: Dict[str, Any], filename: str, suggested_paths: Dict[str, List[str]]) -> Dict[str, List[str]]:
    year = _extract_year_from_tosec_info(tosec_info, filename)
    if not year or not isinstance(suggested_paths, dict):
        return suggested_paths

    out: Dict[str, List[str]] = {}
    for coll, paths in suggested_paths.items():
        if not isinstance(paths, list):
            out[coll] = paths
            continue
        out[coll] = [_fix_homebrew_year_bucket_in_subpath(p, year) for p in paths]
    return out


def write_copy_log(collection: str, files_and_destinations: list) -> str:
    """
    Escribe un archivo de log con los destinos de copia.
    files_and_destinations: lista de tuplas (filename, dest_path)
    Formato: COLECCION_YYYY-MM-DD_HH-MM.txt (agrupa por minuto)
    Retorna la ruta del archivo de log creado.
    """
    if not files_and_destinations:
        return ""
    
    timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M")
    log_filename = f"{collection}_{timestamp}.txt"
    log_path = os.path.join(CONFIG['TEMP_PATH'], log_filename)
    
    try:
        file_exists = os.path.exists(log_path)
        
        with open(log_path, 'a', encoding='utf-8') as f:
            if not file_exists:
                f.write(f"# Log de copias a {collection}\n")
                f.write(f"# Fecha: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"# {'='*60}\n\n")
            
            for filename, dest_path in files_and_destinations:
                f.write(f"Archivo: {filename}\n")
                f.write(f"  -> {dest_path}\n\n")
        
        print(f"[LOG] Escrito log en: {log_path}")
        return log_path
    except Exception as e:
        print(f"[LOG ERROR] Error escribiendo log: {e}")
        return ""

@app.route("/", defaults={"path": ""})
@app.route("/<path:path>")
def serve_frontend(path=""):
    """Sirve el frontend (SPA) desde build/ (o frontend/) y hace fallback a index.html."""
    if path:
        fp = Path(FRONTEND_DIR) / path
        if fp.exists() and fp.is_file():
            return send_from_directory(str(FRONTEND_DIR), path)
    return send_from_directory(str(FRONTEND_DIR), "index.html")
@app.route('/api/config')
def get_config():
    ts_full_path = os.path.join(CONFIG['TS_PATH'], CONFIG['TS_TOSEC_SUBPATH'])
    versioning = get_version_status()
    return jsonify({
        'feature_flags': FEATURE_FLAGS,
        'versioning': versioning,
        'root_path': CONFIG.get('ROOT_PATH'),
        'version': CONFIG.get('VERSION'),
        'collections': {
            'FE': {'name': 'Full Edition', 'path': CONFIG['FE_PATH'], 'exists': os.path.exists(CONFIG['FE_PATH'])},
            'TS': {'name': 'The Spectrum', 'path': ts_full_path, 'exists': os.path.exists(ts_full_path)},
            'TEMP': {'name': 'TEMP', 'path': CONFIG['TEMP_PATH'], 'exists': os.path.exists(CONFIG['TEMP_PATH'])},
            'CONV': {'name': 'CONV', 'path': CONFIG.get('CONV_PATH'), 'exists': os.path.exists(CONFIG.get('CONV_PATH',''))}
        },
        'temp_path': CONFIG['TEMP_PATH'],
        'temp_exists': os.path.exists(CONFIG['TEMP_PATH']),
        'conv_path': CONFIG.get('CONV_PATH'),
        'conv_exists': os.path.exists(CONFIG.get('CONV_PATH', ''))
    })


@app.route('/api/version/status')
def api_version_status():
    return jsonify(get_version_status())

@app.route('/api/version/apply', methods=['POST'])
def api_version_apply():
    global scanner, cache
    if compress_status.get('running'):
        return jsonify({'ok': False, 'error': 'No se puede cambiar versión mientras hay una compresión en curso'}), 400

    data = request.get_json(silent=True) or {}
    mode = str(data.get('mode', '')).strip().lower()
    ver = str(data.get('version', '')).strip()
    persist = bool(data.get('persist', True))
    auto_apply_flag = data.get('auto_apply_version', None)

    if mode == 'auto':
        st = get_version_status()
        ver = st.get('detected_latest_version') or ''
        if not ver:
            return jsonify({'ok': False, 'error': 'No se detectó ninguna versión válida'}), 400

    res = apply_version(ver, persist=persist, auto_apply_flag=auto_apply_flag)
    if not res.get('ok'):
        return jsonify(res), 400

    # Reinit scanner + limpiar cache
    try:
        scanner = DirectoryScanner(CONFIG)
    except Exception:
        pass
    cache = {'FE': None, 'TS': None, 'TEMP': None, 'CONV': None, 'stats': None}

    return jsonify(res)

@app.route('/api/scan/<collection>')
def scan_collection(collection):
    if collection not in ['FE', 'TS', 'TEMP', 'CONV']:
        return jsonify({'error': 'Colección inválida'}), 400
    path = get_collection_base_path(collection)
    if not os.path.exists(path):
        return jsonify({'error': f'La ruta {path} no existe'}), 404
    try:
        structure = scanner.scan_root_folders(path, max_depth=3)
        cache[collection] = structure
        return jsonify(structure)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/browse/<collection>')
def browse_root(collection):
    """Navegar la raíz de una colección"""
    if collection not in ['FE', 'TS', 'TEMP', 'CONV']:
        return jsonify({'error': 'Colección inválida'}), 400
    base_path = get_collection_base_path(collection)
    if not os.path.exists(base_path):
        return jsonify({'error': f'Ruta base no encontrada'}), 404
    try:
        items = scanner.get_folder_contents(base_path, collection=collection)
        return jsonify(items)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/browse/<collection>/<path:subpath>')
def browse_path(collection, subpath):
    if collection not in ['FE', 'TS', 'TEMP', 'CONV']:
        return jsonify({'error': 'Colección inválida'}), 400
    base_path = get_collection_base_path(collection)
    full_path = os.path.join(base_path, subpath)
    if not os.path.exists(full_path):
        return jsonify({'error': f'Ruta no encontrada: {subpath}'}), 404
    try:
        items = scanner.get_folder_contents(full_path, collection=collection)
        return jsonify(items)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/temp/scan')
def scan_temp():
    src_name = request.args.get('src', 'TEMP').upper()
    stage_path = get_stage_path(src_name)
    if not os.path.exists(stage_path):
        return jsonify({'error': f'La carpeta {src_name} no existe'}), 404
    try:
        files = scanner.scan_temp_files(stage_path)
        cache[src_name] = files
        return jsonify(files)
    except Exception as e:
        return jsonify({'error': str(e)}), 500




# =========================
# CONVERTIR (.z80/.sna/.tzx -> .tap)
# =========================

def _write_convert_log(entries, temp_dir: str) -> tuple[str, str]:
    """Crea un log de conversion dentro de CONV y devuelve (log_path, log_text)."""
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    log_filename = f"CONVERT_{ts}.txt"
    log_path = os.path.join(temp_dir, log_filename)

    lines = []
    lines.append(f"# ZX Organizer - Log de conversion")
    lines.append(f"# Fecha: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

    for e in entries:
        lines.append(f"Archivo: {e.get('input_name','?')}")
        lines.append(f"  Tipo: {e.get('kind','?')}")
        lines.append(f"  Origen: {e.get('input_path','')}")
        lines.append(f"  Destino: {e.get('output_path','')}")
        lines.append(f"  Comando: {e.get('command','')}")
        lines.append(f"  Return code: {e.get('returncode','')}")
        if e.get('stdout'):
            lines.append("  STDOUT:")
            for ln in e['stdout'].splitlines():
                lines.append(f"    {ln}")
        if e.get('stderr'):
            lines.append("  STDERR:")
            for ln in e['stderr'].splitlines():
                lines.append(f"    {ln}")
        if e.get('error'):
            lines.append(f"  ERROR: {e['error']}")
        lines.append("")

    log_text = "\n".join(lines)
    try:
        os.makedirs(temp_dir, exist_ok=True)
        with open(log_path, 'w', encoding='utf-8') as f:
            f.write(log_text)
    except Exception as ex:
        # Si falla el log a disco, al menos devolvemos el texto
        print(f"[CONVERT LOG ERROR] {ex}")
        return "", log_text

    return log_path, log_text


def _safe_basename_no_ext(path: str) -> str:
    base = os.path.basename(path)
    name, _ = os.path.splitext(base)
    return name


def _run_z80to_to_tap(input_path: str, temp_dir: str, overwrite: bool) -> dict:
    entry = {
        'kind': 'z80to',
        'input_path': input_path,
        'input_name': os.path.basename(input_path),
    }

    z80to_exe = CONFIG.get('Z80TO_EXE') or ''
    if not z80to_exe or not os.path.exists(z80to_exe):
        entry['error'] = f"No se encontró z80to.exe en: {z80to_exe}"
        return entry

    base_name = _safe_basename_no_ext(input_path)
    dest_tap = os.path.join(temp_dir, base_name + '.tap')
    entry['output_path'] = dest_tap

    if os.path.exists(dest_tap) and not overwrite:
        entry['error'] = 'Ya existe en CONV (usa overwrite=true)'
        return entry

    work_dir = os.path.join(temp_dir, '_convert_work', datetime.now().strftime('%Y%m%d_%H%M%S_%f'))
    os.makedirs(work_dir, exist_ok=True)

    # Copiar input al work_dir para que la salida salga ahí con el mismo nombre
    local_in = os.path.join(work_dir, os.path.basename(input_path))
    try:
        shutil.copy2(input_path, local_in)
    except Exception as ex:
        entry['error'] = f"No se pudo copiar a workdir: {ex}"
        return entry

    cmd = [z80to_exe, '-t', local_in]
    entry['command'] = ' '.join([f'"{c}"' if ' ' in c else c for c in cmd])

    try:
        p = subprocess.run(cmd, cwd=work_dir, capture_output=True, text=True)
        entry['returncode'] = p.returncode
        entry['stdout'] = p.stdout
        entry['stderr'] = p.stderr
    except Exception as ex:
        entry['error'] = f"Error ejecutando z80to.exe: {ex}"
        return entry

    # Buscar el .tap generado
    expected = os.path.join(work_dir, base_name + '.tap')
    expected_caps = os.path.join(work_dir, base_name + '.TAP')
    produced = None
    if os.path.exists(expected):
        produced = expected
    elif os.path.exists(expected_caps):
        produced = expected_caps
    else:
        # fallback: cualquier tap en el directorio
        for fn in os.listdir(work_dir):
            if fn.lower().endswith('.tap'):
                produced = os.path.join(work_dir, fn)
                break

    if not produced or not os.path.exists(produced):
        entry['error'] = 'z80to.exe no generó un .tap (o no se encontró el output)'
        return entry

    # Forzar nombre exacto: base_name.tap
    try:
        if os.path.exists(dest_tap) and overwrite:
            os.remove(dest_tap)
        shutil.copy2(produced, dest_tap)
        entry['success'] = True
    except Exception as ex:
        entry['error'] = f"No se pudo copiar el .tap a CONV: {ex}"
        return entry
    finally:
        try:
            shutil.rmtree(work_dir, ignore_errors=True)
        except Exception:
            pass

    return entry


def _run_tzxtap_to_tap(input_path: str, temp_dir: str, overwrite: bool, ignore_blocks: bool) -> dict:
    entry = {
        'kind': 'tzxtap',
        'input_path': input_path,
        'input_name': os.path.basename(input_path),
    }

    base_name = _safe_basename_no_ext(input_path)
    dest_tap = os.path.join(temp_dir, base_name + '.tap')
    entry['output_path'] = dest_tap

    if os.path.exists(dest_tap) and not overwrite:
        entry['error'] = 'Ya existe en CONV (usa overwrite=true)'
        return entry

    # Preferir el CLI tzxtap si existe
    tzxtap_exe = shutil.which('tzxtap')
    if tzxtap_exe:
        cmd = [tzxtap_exe]
    else:
        # Fallback: intentar como módulo (puede no existir en algunas versiones)
        cmd = [sys.executable, '-m', 'tzxtools.tzxtap']

    cmd += ['--to', dest_tap]
    if ignore_blocks:
        cmd += ['--ignore']
    cmd += [input_path]

    entry['command'] = ' '.join([f'"{c}"' if ' ' in c else c for c in cmd])

    try:
        p = subprocess.run(cmd, capture_output=True, text=True)
        entry['returncode'] = p.returncode
        entry['stdout'] = p.stdout
        entry['stderr'] = p.stderr
    except Exception as ex:
        entry['error'] = f"Error ejecutando tzxtap: {ex}"
        return entry

    if p.returncode != 0:
        entry['error'] = 'tzxtap devolvió error'
        return entry

    if not os.path.exists(dest_tap):
        entry['error'] = 'tzxtap no generó el .tap'
        return entry

    entry['success'] = True
    return entry


@app.route('/api/convert/run', methods=['POST'])
def convert_run():
    data = request.get_json() or {}
    inputs = data.get('inputs') or []
    overwrite = bool(data.get('overwrite', False))
    ignore_blocks = bool(data.get('ignore_blocks', False))

    out_dir = CONFIG.get('CONV_PATH', '')
    if not out_dir:
        return jsonify({'success': False, 'error': 'CONV_PATH no configurado'}), 500

    if not os.path.exists(out_dir):
        try:
            os.makedirs(out_dir, exist_ok=True)
        except Exception as ex:
            return jsonify({'success': False, 'error': f'No se pudo crear CONV: {ex}'}), 500

    entries = []

    for ip in inputs:
        if not ip:
            continue
        if not os.path.exists(ip):
            entries.append({'input_path': ip, 'input_name': os.path.basename(ip), 'error': 'Archivo no existe'})
            continue

        ext = os.path.splitext(ip)[1].lower()
        if ext in ('.z80', '.sna'):
            entries.append(_run_z80to_to_tap(ip, out_dir, overwrite))
        elif ext == '.tzx':
            entries.append(_run_tzxtap_to_tap(ip, out_dir, overwrite, ignore_blocks))
        else:
            entries.append({'input_path': ip, 'input_name': os.path.basename(ip), 'error': f'Extensión no soportada: {ext}'})

    log_path, log_text = _write_convert_log(entries, out_dir)

    ok = sum(1 for e in entries if e.get('success'))
    fail = len(entries) - ok

    return jsonify({
        'success': fail == 0,
        'ok': ok,
        'fail': fail,
        'results': entries,
        'log_path': log_path,
        'log_text': log_text,
    })
@app.route('/api/temp/preview', methods=['POST'])
def preview_temp_copy():
    """
    Muestra vista previa de los destinos antes de copiar a FE/TS real.
    Solo procesa archivos TOSEC válidos (sin .zip, .rar, etc.)
    """
    data = request.get_json() or {}
    target_collection = data.get('target_collection', 'TS')
    selected_files = data.get('selected_files', None)
    
    src_name = request.args.get('src', 'TEMP').upper()
    temp_path = get_stage_path(src_name)
    if not temp_path or not os.path.exists(temp_path):
        return jsonify({'success': False, 'error': f'Carpeta {src_name} no existe'})
    
    files_preview = []
    
    for filename in os.listdir(temp_path):
        file_path = os.path.join(temp_path, filename)
        if not os.path.isfile(file_path):
            # Si se pedían archivos concretos, reflejar el fallo sin romper la preview
            if isinstance(selected_files, list) and filename in selected_files:
                files_preview.append({
                    'filename': filename,
                    'tosec_info': None,
                    'dest_paths': [],
                    'has_destinations': False,
                    'error': 'Archivo no encontrado'
                })
            continue
        
        ext = os.path.splitext(filename)[1].lower()
        # Solo procesar archivos TOSEC válidos (sin .zip ni otros comprimidos)
        if ext not in scanner.TOSEC_EXTENSIONS:
            continue
        
        try:
            tosec_info = scanner._parse_tosec_filename(filename)
            suggested_paths = scanner._suggest_destination(tosec_info, ext, filename)
            suggested_paths = _fix_suggested_paths_homebrew(tosec_info, filename, suggested_paths)
            paths_for_collection = suggested_paths.get(target_collection, [])
            
            files_preview.append({
                'filename': filename,
                'tosec_info': tosec_info,
                'dest_paths': paths_for_collection,
                'destinations_full': _build_destinations_full('TOSEC', target_collection, paths_for_collection),
                'has_destinations': len(paths_for_collection) > 0
            })
        except Exception as e:
            files_preview.append({
                'filename': filename,
                'tosec_info': None,
                'dest_paths': [],
                'has_destinations': False,
                'error': str(e)
            })
    
    return jsonify({
        'success': True,
        'files': files_preview,
        'target_collection': target_collection,
        'total_files': len(files_preview)
    })

@app.route('/api/temp/delete', methods=['POST'])
def delete_temp_file():
    data = request.get_json() or {}
    filename = data.get('filename')
    src_name = (data.get('src') or 'TEMP').upper()
    if not filename:
        return jsonify({'error': 'No se proporcionó nombre de archivo'}), 400
    stage_path = get_stage_path(src_name)
    try:
        file_path = os.path.join(stage_path, filename)
        if not _inside_any(file_path, [stage_path]):
            return jsonify({'success': False, 'error': 'Ruta no permitida'}), 403
        if not os.path.isfile(file_path):
            return jsonify({'success': False, 'error': 'Archivo no encontrado'}), 404
        where = _to_trash(file_path)
        cache[src_name] = None
        return jsonify({'success': True, 'message': f'Archivo {filename} quitado de {src_name}'
                        + (' (está en la papelera)' if where == 'papelera' else f' (apartado en {where})'),
                        'trash': where})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/temp/copy', methods=['POST'])
def copy_temp_to_collection():
    """
    Copia archivos de TEMP a FE/TS usando las rutas sugeridas.
    Solo procesa archivos TOSEC válidos (sin .zip, .rar, etc.)
    """
    data = request.get_json() or {}
    target_collection = data.get('target_collection', 'TS')
    selected_files = data.get('selected_files', None)
    
    src_name = request.args.get('src', 'TEMP').upper()
    temp_path = get_stage_path(src_name)
    if not temp_path or not os.path.exists(temp_path):
        return jsonify({'success': False, 'error': f'Carpeta {src_name} no existe'})
    
    base_path = get_collection_base_path(target_collection)
    if not base_path:
        return jsonify({'success': False, 'error': f'Colección {target_collection} no configurada'})
    

    results = []
    total_errors = 0

    def _unique_preserve(seq):
        seen = set()
        out = []
        for x in (seq or []):
            if not x:
                continue
            s = str(x)
            if s in seen:
                continue
            seen.add(s)
            out.append(s)
        return out

    if selected_files is not None:
        if not isinstance(selected_files, list):
            return jsonify({'success': False, 'error': 'selected_files debe ser una lista'}), 400
        files_to_process = _unique_preserve(selected_files)
    else:
        files_to_process = os.listdir(temp_path)

    for filename in files_to_process:

        file_path = os.path.join(temp_path, filename)
        if not os.path.isfile(file_path):
            if selected_files is not None:
                results.append({'filename': filename, 'success': False, 'error': 'Archivo no encontrado'})
                total_errors += 1
            continue
        
        ext = os.path.splitext(filename)[1].lower()
        # Solo procesar archivos TOSEC válidos (sin .zip ni otros comprimidos)
        if ext not in scanner.TOSEC_EXTENSIONS:
            continue
        
        try:
            tosec_info = scanner._parse_tosec_filename(filename)
            suggested_paths = scanner._suggest_destination(tosec_info, ext, filename)
            suggested_paths = _fix_suggested_paths_homebrew(tosec_info, filename, suggested_paths)
            paths_for_collection = suggested_paths.get(target_collection, [])
            
            if not paths_for_collection:
                results.append({
                    'filename': filename,
                    'success': False,
                    'error': 'Sin destinos sugeridos'
                })
                continue
            copy_out = _copy_to_all_targets(file_path, 'TOSEC', target_collection, paths_for_collection)
            all_ok = (copy_out.get('total_ops', 0) > 0 and copy_out.get('ok_ops', 0) == copy_out.get('total_ops', 0))
            if not all_ok:
                total_errors += 1

            results.append({
                'filename': filename,
                'success': all_ok,
                'dest_paths': paths_for_collection,
                'copy_report': copy_out.get('copy_report', []),
                'ok_ops': copy_out.get('ok_ops', 0),
                'total_ops': copy_out.get('total_ops', 0),
            })
            
        except Exception as e:
            results.append({
                'filename': filename,
                'success': False,
                'error': str(e)
            })
    
    # Invalidar caches
    cache['FE'] = None
    cache['TS'] = None
    
    # Generar log de copias exitosas# Generar log de copias exitosas
    log_path = ""
    successful_copies = []
    for r in results:
        for line in (r.get('copy_report') or []):
            if isinstance(line, str) and line.startswith('✓'):
                successful_copies.append((r.get('filename', ''), line))
    
    if successful_copies:
        log_path = write_copy_log(target_collection, successful_copies)
    
    return jsonify({
        'success': True,
        'results': results,
        'total': len(results),
        'copied': sum(1 for r in results if r.get('success')),
        'log_file': os.path.basename(log_path) if log_path else None
    })

@app.route('/api/open-file', methods=['POST'])
def open_file():
    data = request.get_json()
    file_path = data.get('path')
    if not file_path or not os.path.exists(file_path):
        return jsonify({'error': 'Archivo no encontrado'}), 404
    try:
        if platform.system() == 'Windows':
            os.startfile(file_path)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/serve-file')
def serve_file():
    file_path = request.args.get('path')
    if not file_path:
        return jsonify({'error': 'Path no especificado'}), 400
    
    allowed_roots = [CONFIG['FE_PATH'], CONFIG['TS_PATH'], CONFIG['TEMP_PATH']]
    is_allowed = any(file_path.startswith(root) for root in allowed_roots)
    
    if not is_allowed or not os.path.exists(file_path):
        return jsonify({'error': 'Acceso denegado'}), 404
    
    directory = os.path.dirname(file_path)
    filename = os.path.basename(file_path)
    return send_from_directory(directory, filename, as_attachment=False)

@app.route('/api/copy-between', methods=['POST'])
def copy_between_collections():
    data = request.get_json()
    source_path = data.get('source_path')
    dest_collection = data.get('dest_collection')
    dest_folder = data.get('dest_folder')
    
    if not source_path or not dest_collection or not os.path.exists(source_path):
        return jsonify({'error': 'Parámetros inválidos'}), 400
    
    try:
        filename = os.path.basename(source_path)
        dest_base = get_collection_base_path(dest_collection)
        dest_full = os.path.join(dest_base, dest_folder, filename) if dest_folder else os.path.join(dest_base, filename)
        
        os.makedirs(os.path.dirname(dest_full), exist_ok=True)
        shutil.copy2(source_path, dest_full)
        
        cache['FE'] = None
        cache['TS'] = None
        
        return jsonify({'success': True, 'message': f'Copiado: {filename}'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/copy-folder', methods=['POST'])
def copy_folder_between_collections():
    """Copia una carpeta completa entre colecciones"""
    data = request.get_json()
    source_path = data.get('source_path')
    dest_collection = data.get('dest_collection')
    dest_folder = data.get('dest_folder', '')
    folder_name = data.get('folder_name')
    
    if not source_path or not dest_collection or not os.path.isdir(source_path):
        return jsonify({'error': 'Parámetros inválidos o carpeta no existe'}), 400
    
    try:
        dest_base = get_collection_base_path(dest_collection)
        if not dest_base:
            return jsonify({'error': f'Colección {dest_collection} no configurada'}), 400
        
        # Construir ruta destino
        if dest_folder:
            dest_full = os.path.join(dest_base, dest_folder, folder_name)
        else:
            dest_full = os.path.join(dest_base, folder_name)
        
        # Si ya existe, sobrescribir contenido
        if os.path.exists(dest_full):
            # Copiar sobrescribiendo archivos existentes
            files_copied = 0
            for root, dirs, files in os.walk(source_path):
                rel_path = os.path.relpath(root, source_path)
                dest_dir = os.path.join(dest_full, rel_path) if rel_path != '.' else dest_full
                os.makedirs(dest_dir, exist_ok=True)
                
                for file in files:
                    src_file = os.path.join(root, file)
                    dst_file = os.path.join(dest_dir, file)
                    shutil.copy2(src_file, dst_file)  # Siempre sobrescribe
                    files_copied += 1
        else:
            # Copiar carpeta completa
            shutil.copytree(source_path, dest_full)
            files_copied = sum(len(files) for _, _, files in os.walk(dest_full))
        
        cache['FE'] = None
        cache['TS'] = None
        
        return jsonify({
            'success': True, 
            'message': f'Carpeta copiada: {folder_name}',
            'files_copied': files_copied
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/multicopy/execute', methods=['POST'])
def multicopy_execute():
    data = request.get_json()
    files = data.get('files', [])  # list of source file paths (absolute or relative to TEMP)
    dest_collection = data.get('dest_collection')  # 'FE', 'TS' or 'UPD'
    dest_path = data.get('dest_path', '')  # subfolder relativo O ruta absoluta
    full_dest_path_param = data.get('full_dest_path')  # ruta absoluta directa (opcional)

    if not files or dest_collection not in ['FE', 'TS', 'UPD']:
        return jsonify({'error': 'Faltan archivos o colección destino inválida'}), 400

    print(f"[MULTICOPY] files={files}")
    print(f"[MULTICOPY] dest_collection={dest_collection}")
    print(f"[MULTICOPY] full_dest_path_param={full_dest_path_param}")

    # Si se proporciona full_dest_path, usarlo directamente
    # En Windows, verificamos si tiene letra de unidad (ej: c:\)
    is_absolute = full_dest_path_param and (os.path.isabs(full_dest_path_param) or (len(full_dest_path_param) > 2 and full_dest_path_param[1] == ':'))
    
    print(f"[MULTICOPY] is_absolute={is_absolute}")
    
    if is_absolute:
        full_dest_path = full_dest_path_param
        print(f"[MULTICOPY] Usando ruta absoluta: {full_dest_path}")
    else:
        base_path = get_collection_base_path(dest_collection)
        print(f"[MULTICOPY] base_path={base_path}, dest_path={dest_path}")
        if not base_path:
            return jsonify({'error': 'Colección destino no encontrada'}), 400
        full_dest_path = os.path.join(base_path, dest_path) if dest_path else base_path
        print(f"[MULTICOPY] Calculando ruta: {full_dest_path}")

    # Verificar que la ruta está dentro de las colecciones permitidas
        # Verificar que la ruta está dentro de las colecciones permitidas (LOCAL + NAS)
    ver = str(CONFIG.get("VERSION") or "").strip()
    ts_sub = str(CONFIG.get("TS_TOSEC_SUBPATH") or "").strip()

    allowed_roots = [
        CONFIG.get('FE_PATH', ''),
        CONFIG.get('TS_PATH', ''),  # raíz TS (sin TOSEC_v)
        os.path.join(CONFIG.get('TS_PATH', ''), ts_sub) if (CONFIG.get('TS_PATH') and ts_sub) else '',
        CONFIG.get('UPDATES_TOSEC_PATH', ''),
    ]

    # Mirrors NAS para Multicopia (sin TS_TOSEC_SUBPATH)
    try:
        for m in (_DEFAULT_MIRROR_BASES or []):
            base = (m.get("root") or "").strip()
            if not base or not ver:
                continue
            allowed_roots.append(os.path.join(base, f"ZX_v{ver}_FE"))
            allowed_roots.append(os.path.join(base, f"ZX_v{ver}_TS"))
    except Exception:
        pass

    allowed_roots = [os.path.normpath(r).lower() for r in allowed_roots if r]  # Normalizar y filtrar
    full_dest_normalized = os.path.normpath(full_dest_path).lower()
    is_allowed = any(full_dest_normalized.startswith(root) for root in allowed_roots)
    if not is_allowed:
        return jsonify({'error': f'Ruta destino no permitida: {full_dest_path}'}), 403

    os.makedirs(full_dest_path, exist_ok=True)

    results = []
    success_count = 0
    for src in files:
        if not os.path.isabs(src):
            src = os.path.join(CONFIG['TEMP_PATH'], src)
        if not os.path.exists(src):
            results.append({'file': os.path.basename(src), 'status': 'error', 'message': 'No encontrado'})
            continue
        try:
            dest_item = os.path.join(full_dest_path, os.path.basename(src))
            if os.path.isdir(src):
                # Es una carpeta - usar copytree
                if os.path.exists(dest_item):
                    # Si existe, copiar contenido sobrescribiendo
                    for root, dirs, files_in_dir in os.walk(src):
                        rel_path = os.path.relpath(root, src)
                        dest_dir = os.path.join(dest_item, rel_path) if rel_path != '.' else dest_item
                        os.makedirs(dest_dir, exist_ok=True)
                        for file in files_in_dir:
                            shutil.copy2(os.path.join(root, file), os.path.join(dest_dir, file))
                else:
                    shutil.copytree(src, dest_item)
                results.append({'file': os.path.basename(src), 'status': 'ok', 'type': 'folder', 'dest': dest_item})
            else:
                # Es un archivo
                shutil.copy2(src, dest_item)
                results.append({'file': os.path.basename(src), 'status': 'ok', 'type': 'file', 'dest': dest_item})
            success_count += 1
        except Exception as e:
            results.append({'file': os.path.basename(src), 'status': 'error', 'message': str(e)})

    # Generar log de copias exitosas
    log_path = ""
    successful_copies = [(r['file'], r.get('dest', '')) for r in results if r['status'] == 'ok']
    if successful_copies:
        log_path = write_copy_log(dest_collection, successful_copies)

    # Invalidate caches for both collections
    cache['FE'] = None
    cache['TS'] = None
    if success_count:
        try:
            smart_mark_dirty()
        except Exception:
            pass

    return jsonify({
        'success': success_count > 0,
        'copied': success_count,
        'total': len(files),
        'details': results,
        'log_file': os.path.basename(log_path) if log_path else None
    })

@app.route('/api/cache/clear')
def clear_cache():
    global cache
    cache = {'FE': None, 'TS': None, 'TEMP': None, 'CONV': None, 'stats': None}
    return jsonify({'message': 'Caché limpiada'})

@app.route('/api/process-file', methods=['POST'])
def process_file():
    data = request.get_json()
    filename = data.get('filename')
    destinations = data.get('destinations', {})
    if not filename:
        return jsonify({'error': 'No se proporcionó nombre'}), 400
    try:
        result = scanner.process_temp_file(filename, destinations)
        cache['FE'] = None
        cache['TS'] = None
        cache['TEMP'] = None
        return jsonify(result)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/browse-folders/<collection>')
def browse_folders_for_rules(collection):
    if collection not in ['FE', 'TS', 'TEMP', 'CONV']:
        return jsonify({'error': 'Colección inválida'}), 400
    base_path = get_collection_base_path(collection)
    try:
        folders = []
        for item in sorted(os.listdir(base_path)):
            item_path = os.path.join(base_path, item)
            if os.path.isdir(item_path):
                folders.append({'name': item, 'path': item, 'has_subfolders': scanner._has_subfolders(item_path)})
        return jsonify({'folders': folders, 'base': ''})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/browse-folders/<collection>/<path:subpath>')
def browse_subfolders_for_rules(collection, subpath):
    if collection not in ['FE', 'TS', 'TEMP', 'CONV']:
        return jsonify({'error': 'Colección inválida'}), 400
    base_path = get_collection_base_path(collection)
    full_path = os.path.join(base_path, subpath)
    if not os.path.exists(full_path):
        return jsonify({'error': 'Ruta no encontrada'}), 404
    try:
        folders = []
        for item in sorted(os.listdir(full_path)):
            item_path = os.path.join(full_path, item)
            if os.path.isdir(item_path):
                folders.append({'name': item, 'path': os.path.join(subpath, item), 'has_subfolders': scanner._has_subfolders(item_path)})
        return jsonify({'folders': folders, 'base': subpath})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ============== COMPRESIÓN CON PROGRESO ==============

@app.route('/api/compress/start', methods=['POST'])
def compress_start():
    global compress_status
    
    if compress_status['running']:
        return jsonify({'error': 'Ya hay una compresión en curso'}), 400
    
    data = request.get_json()
    collection = data.get('collection')
    dest_path = data.get('dest_path', r'c:\ZX\TOSEC\Backups')
    volume_size_mb = data.get('volume_size_mb', 4700)
    compress_format = data.get('format', 'zip')
    
    if not collection or not dest_path:
        return jsonify({'error': 'Faltan parámetros'}), 400
    
    # Obtener la ruta fuente y nombre del archivo
    if collection == 'FE':
        source_path = CONFIG['FE_PATH']
        # Nombre del archivo = nombre de la carpeta raíz (ej: ZX_v41_FE)
        archive_name = os.path.basename(source_path.rstrip('/\\'))
    else:  # TS
        # Para TS comprimimos la carpeta raíz TS, no la subcarpeta TOSEC
        source_path = CONFIG['TS_PATH']
        # Nombre del archivo = nombre de la carpeta raíz TS (ej: ZX_v41_TS)
        archive_name = os.path.basename(source_path.rstrip('/\\'))
    
    if not os.path.exists(source_path):
        return jsonify({'error': f'Ruta fuente no existe: {source_path}'}), 400
    
    # Reset status
    compress_status = {'running': True, 'progress': 'Iniciando...', 'percent': 0, 'done': False, 'error': None}
    
    def run_compression():
        global compress_status, compress_cancel_flag, compress_process
        compress_cancel_flag = False
        try:
            # Buscar 7-Zip
            seven_zip_paths = [
                r'C:\Program Files\7-Zip\7z.exe',
                r'C:\Program Files (x86)\7-Zip\7z.exe',
                '7z'
            ]
            seven_zip_path = None
            for p in seven_zip_paths:
                if os.path.exists(p) or p == '7z':
                    seven_zip_path = p
                    break
            
            if not seven_zip_path:
                compress_status['error'] = '7-Zip no encontrado'
                compress_status['running'] = False
                return
            
            # Calcular tamaño total
            compress_status['progress'] = 'Calculando tamaño...'
            total_size = 0
            file_count = 0
            for root, dirs, files in os.walk(source_path):
                if compress_cancel_flag:
                    compress_status['error'] = 'Cancelado por el usuario'
                    compress_status['running'] = False
                    return
                for f in files:
                    try:
                        total_size += os.path.getsize(os.path.join(root, f))
                        file_count += 1
                    except:
                        pass
            
            size_gb = total_size / (1024 * 1024 * 1024)
            compress_status['progress'] = f'Total: {file_count:,} archivos ({size_gb:.2f} GB)'
            
            # Crear carpeta destino
            os.makedirs(dest_path, exist_ok=True)
            
            # Construir comando
            ext = 'zip' if compress_format == 'zip' else '7z'
            archive_file = os.path.join(dest_path, f'{archive_name}.{ext}')
            
            # Eliminar archivo existente si hay
            for old_file in os.listdir(dest_path):
                if old_file.startswith(archive_name) and (old_file.endswith('.zip') or old_file.endswith('.7z') or '.zip.' in old_file or '.7z.' in old_file):
                    try:
                        os.remove(os.path.join(dest_path, old_file))
                    except:
                        pass
            
            # Para incluir la carpeta raíz en el ZIP, ejecutamos desde el directorio padre
            # y comprimimos la carpeta por nombre
            parent_dir = os.path.dirname(source_path.rstrip('/\\'))
            folder_name = os.path.basename(source_path.rstrip('/\\'))
            
            if compress_format == 'zip':
                cmd = [seven_zip_path, 'a', '-tzip', f'-v{volume_size_mb}m', '-mx=5', '-bsp1', archive_file, folder_name]
            else:
                cmd = [seven_zip_path, 'a', '-t7z', f'-v{volume_size_mb}m', '-mx=5', '-bsp1', archive_file, folder_name]
            
            compress_status['progress'] = f'Comprimiendo {archive_name}...'
            
            # Ejecutar con captura de salida - desde el directorio padre para incluir carpeta raíz
            compress_process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                cwd=parent_dir
            )
            
            # Parsear progreso
            for line in compress_process.stdout:
                if compress_cancel_flag:
                    compress_process.terminate()
                    compress_status['error'] = 'Cancelado por el usuario'
                    compress_status['running'] = False
                    compress_process = None
                    # Limpiar archivos temporales/parciales
                    try:
                        for tmp_file in os.listdir(dest_path):
                            if tmp_file.startswith(archive_name):
                                os.remove(os.path.join(dest_path, tmp_file))
                    except:
                        pass
                    return
                line = line.strip()
                if '%' in line:
                    try:
                        # Buscar porcentaje en la línea (ej: "45%")
                        import re
                        match = re.search(r'(\d+)%', line)
                        if match:
                            pct = int(match.group(1))
                            compress_status['percent'] = pct
                            compress_status['progress'] = f'Comprimiendo {archive_name}... {pct}%'
                    except:
                        pass
            
            compress_process.wait()
            
            if compress_cancel_flag:
                compress_status['error'] = 'Cancelado por el usuario'
                # Limpiar archivos temporales/parciales
                try:
                    for tmp_file in os.listdir(dest_path):
                        if tmp_file.startswith(archive_name):
                            os.remove(os.path.join(dest_path, tmp_file))
                except:
                    pass
            elif compress_process.returncode == 0:
                # Contar volúmenes creados
                volumes = [f for f in os.listdir(dest_path) if f.startswith(archive_name) and (f'.{ext}' in f)]
                compress_status['progress'] = f'¡Completado! {len(volumes)} volumen(es) de {archive_name}'
                compress_status['percent'] = 100
                compress_status['done'] = True
            else:
                compress_status['error'] = f'Error en 7-Zip (código {compress_process.returncode})'
        except Exception as e:
            compress_status['error'] = str(e)
        finally:
            compress_status['running'] = False
            compress_process = None
    
    # Ejecutar en thread separado
    thread = threading.Thread(target=run_compression)
    thread.daemon = True
    thread.start()
    
    return jsonify({'success': True, 'message': f'Compresión de {archive_name} iniciada'})

@app.route('/api/compress/status')
def compress_get_status():
    return jsonify(compress_status)

@app.route('/api/compress/cancel', methods=['POST'])
def compress_cancel():
    global compress_cancel_flag, compress_process, compress_status
    compress_cancel_flag = True
    if compress_process:
        try:
            compress_process.terminate()
        except:
            pass
    compress_status['progress'] = 'Cancelando...'
    return jsonify({'success': True, 'message': 'Cancelación solicitada'})

# ============== MULTICOPIA ==============

@app.route('/api/multicopy', methods=['POST'])
def multicopy_files():
    data = request.get_json()
    files = data.get('files', [])
    destinations = data.get('destinations', [])
    
    if not files or not destinations:
        return jsonify({'error': 'Faltan archivos o destinos'}), 400
    
    results = []
    success_count = 0
    
    try:
        for file_path in files:
            if not os.path.isabs(file_path):
                file_path = os.path.join(CONFIG['TEMP_PATH'], file_path)
            
            if not os.path.exists(file_path):
                results.append({'file': os.path.basename(file_path), 'status': 'error', 'message': 'No encontrado'})
                continue
            
            filename = os.path.basename(file_path)
            
            for dest in destinations:
                try:
                    if ':' in dest:
                        coll, subpath = dest.split(':', 1)
                    else:
                        coll = 'FE'
                        subpath = dest
                    
                    base_path = get_collection_base_path(coll)
                    if not base_path:
                        continue
                    
                    full_dest_path = os.path.join(base_path, subpath)
                    os.makedirs(full_dest_path, exist_ok=True)
                    
                    shutil.copy2(file_path, os.path.join(full_dest_path, filename))
                    results.append({'file': filename, 'dest': dest, 'status': 'ok'})
                    success_count += 1
                except Exception as e:
                    results.append({'file': filename, 'dest': dest, 'status': 'error', 'message': str(e)})
        
        cache['FE'] = None
        cache['TS'] = None
        
        return jsonify({
            'success': True,
            'processed': len(files),
            'copied': success_count,
            'details': results
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ============== GESTIÓN DE ARCHIVOS/CARPETAS ==============

def _inside_any(path: str, roots) -> bool:
    """¿path está DENTRO de alguna de las raíces? (sin trucos de '..' ni prefijos parecidos)"""
    return any(r and _is_under(path, r) and _norm_abs(path) != _norm_abs(r) for r in roots)


def _to_trash(path: str) -> str:
    """Quita un archivo o carpeta sin borrarlo del todo.
    Un ARCHIVO de un disco local de Windows va a la Papelera de reciclaje. Las CARPETAS (y lo que
    no pueda ir a la papelera: unidad de red...) se mueven a Backups\\_PAPELERA\\<fecha>, que en el
    mismo disco es instantáneo y no depende del tamaño de la papelera. Devuelve dónde ha ido."""
    path = os.path.abspath(path)
    is_net = path.startswith("\\\\") or path.startswith("//")
    if os.name == "nt" and not is_net and os.path.isfile(path):
        try:
            import ctypes
            from ctypes import wintypes

            class SHFILEOPSTRUCTW(ctypes.Structure):
                _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT),
                            ("pFrom", wintypes.LPCWSTR), ("pTo", wintypes.LPCWSTR),
                            ("fFlags", ctypes.c_uint16), ("fAnyOperationsAborted", wintypes.BOOL),
                            ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
            FO_DELETE, FOF_SILENT, FOF_NOCONFIRMATION, FOF_ALLOWUNDO, FOF_NOERRORUI = 3, 4, 16, 64, 1024
            FOF_WANTNUKEWARNING = 0x4000   # si no cabe en la papelera, preguntar antes de borrar del todo
            op = SHFILEOPSTRUCTW(None, FO_DELETE, path + "\0", None,
                                 FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING,
                                 False, None, None)
            if ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and not op.fAnyOperationsAborted \
                    and not os.path.exists(path):
                return "papelera"
        except Exception as e:
            print(f"[papelera] {e}")
    # plan B: apartar a una carpeta _PAPELERA
    stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    dest_dir = os.path.join(CONFIG.get("BACKUP_PATH") or r"C:\ZX\TOSEC\Backups", "_PAPELERA", stamp)
    os.makedirs(dest_dir, exist_ok=True)
    dest = os.path.join(dest_dir, os.path.basename(path.rstrip("\\/")))
    i = 2
    while os.path.exists(dest):
        b, e = os.path.splitext(os.path.basename(path.rstrip("\\/")))
        dest = os.path.join(dest_dir, f"{b} ({i}){e}")
        i += 1
    shutil.move(path, dest)
    return dest


@app.route('/api/folder/create', methods=['POST'])
def create_folder():
    data = request.get_json()
    collection = data.get('collection')
    path = data.get('path', '')
    name = data.get('name')
    
    if not collection or not name:
        return jsonify({'error': 'Faltan parámetros'}), 400
    
    base_path = get_collection_base_path(collection)
    if not base_path:
        return jsonify({'error': 'Colección inválida'}), 400
    
    full_path = os.path.join(base_path, path, name) if path else os.path.join(base_path, name)
    
    try:
        if os.path.exists(full_path):
            return jsonify({'error': 'La carpeta ya existe'}), 400
        os.makedirs(full_path)
        cache[collection] = None
        return jsonify({'success': True, 'message': f'Carpeta creada: {name}'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/folder/delete', methods=['POST'])
def delete_folder():
    data = request.get_json()
    collection = data.get('collection')
    path = data.get('path')
    full_path = data.get('full_path')  # Ruta completa directa
    force = data.get('force', False)
    
    # Si viene full_path, usarlo directamente
    if full_path and os.path.exists(full_path):
        target_path = full_path
    elif collection and path:
        base_path = get_collection_base_path(collection)
        if not base_path:
            return jsonify({'error': 'Colección inválida'}), 400
        target_path = os.path.join(base_path, path)
    else:
        return jsonify({'error': 'Faltan parámetros'}), 400
    
    if not os.path.exists(target_path):
        return jsonify({'error': 'Carpeta no encontrada'}), 404
    
    # Verificar que está DENTRO de las rutas permitidas (nunca la raíz de una colección)
    allowed_roots = [CONFIG.get('FE_PATH', ''), CONFIG.get('TS_PATH', ''), CONFIG.get('TEMP_PATH', '')]
    if not os.path.isdir(target_path) or not _inside_any(target_path, allowed_roots):
        return jsonify({'error': 'Ruta no permitida'}), 403
    
    try:
        where = None
        if force:
            where = _to_trash(target_path)   # con contenido: a la papelera, no se borra del todo
        else:
            os.rmdir(target_path)
        cache['FE'] = None
        cache['TS'] = None
        msg = 'Carpeta eliminada' + (' (está en la papelera)' if where == 'papelera' else f' (apartada en {where})' if where else '')
        return jsonify({'success': True, 'message': msg, 'trash': where})
    except OSError as e:
        if 'not empty' in str(e).lower() or 'directory not empty' in str(e).lower():
            return jsonify({'error': 'La carpeta no está vacía'}), 400
        return jsonify({'error': str(e)}), 500

@app.route('/api/files/delete', methods=['POST'])
def delete_files():
    data = request.get_json()
    files = data.get('files', [])
    
    if not files:
        return jsonify({'error': 'No se especificaron archivos'}), 400
    
    results = []
    success_count = 0
    
    allowed_roots = [CONFIG['FE_PATH'], CONFIG['TS_PATH'], CONFIG['TEMP_PATH']]
    
    for file_path in files:
        if not isinstance(file_path, str) or not _inside_any(file_path, allowed_roots):
            results.append({'file': file_path, 'status': 'error', 'message': 'Ruta no permitida'})
            continue
        
        if not os.path.isfile(file_path):
            results.append({'file': file_path, 'status': 'error', 'message': 'No encontrado'})
            continue
        
        try:
            where = _to_trash(file_path)
            results.append({'file': os.path.basename(file_path), 'status': 'ok', 'trash': where})
            success_count += 1
        except Exception as e:
            results.append({'file': os.path.basename(file_path), 'status': 'error', 'message': str(e)})
    
    cache['FE'] = None
    cache['TS'] = None
    cache['TEMP'] = None
    
    return jsonify({
        'success': success_count > 0,
        'deleted': success_count,
        'total': len(files),
        'details': results
    })

@app.route('/api/files/rename', methods=['POST'])
def rename_file():
    """Renombrar archivo o carpeta"""
    data = request.get_json()
    old_path = data.get('old_path')
    new_name = data.get('new_name')
    
    if not old_path or not new_name:
        return jsonify({'error': 'Faltan parámetros'}), 400
    
    # Validar que la ruta está permitida
    allowed_roots = [CONFIG['FE_PATH'], CONFIG['TS_PATH'], CONFIG['TEMP_PATH']]
    is_allowed = any(old_path.startswith(root) for root in allowed_roots)
    
    if not is_allowed:
        return jsonify({'error': 'Ruta no permitida'}), 403
    
    if not os.path.exists(old_path):
        return jsonify({'error': 'Archivo no encontrado'}), 404
    
    # Sanitizar nuevo nombre
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        new_name = new_name.replace(char, '')
    new_name = new_name.strip()
    
    if not new_name:
        return jsonify({'error': 'Nombre inválido'}), 400
    
    # Construir nueva ruta
    dir_path = os.path.dirname(old_path)
    new_path = os.path.join(dir_path, new_name)
    
    if os.path.exists(new_path):
        return jsonify({'error': 'Ya existe un archivo con ese nombre'}), 400
    
    try:
        os.rename(old_path, new_path)
        cache['FE'] = None
        cache['TS'] = None
        cache['TEMP'] = None
        return jsonify({
            'success': True,
            'old_name': os.path.basename(old_path),
            'new_name': new_name,
            'new_path': new_path
        })
    except Exception as e:
        return jsonify({'error': str(e)}), 500

# ============== BÚSQUEDA UNIVERSAL ==============

@app.route('/api/search')
def search_files():
    """Búsqueda universal en FE y TS.

    Orden:
      1) Agrupa por "título" (antes del primer paréntesis y sin extensión)
      2) Luego por nombre completo (para que duplicados exactos queden juntos)
      3) Luego por colección (FE antes que TS) y ruta
    """
    query = request.args.get('q', '').strip().lower()

    if len(query) < 2:
        return jsonify({'results': [], 'error': 'Búsqueda muy corta'})

    results = []
    max_results = 500

    # Buscar en FE
    if CONFIG.get('FE_PATH') and os.path.exists(CONFIG['FE_PATH']):
        for root, dirs, files in os.walk(CONFIG['FE_PATH']):
            for f in files:
                if query in f.lower():
                    rel_path = os.path.relpath(os.path.join(root, f), CONFIG['FE_PATH'])
                    results.append({
                        'name': f,
                        'collection': 'FE',
                        'relative_path': rel_path.replace('\\', '/'),
                        'full_path': os.path.join(root, f)
                    })
                    if len(results) >= max_results:
                        break
            if len(results) >= max_results:
                break

    # Buscar en TS
    ts_full_path = os.path.join(CONFIG.get('TS_PATH', ''), CONFIG.get('TS_TOSEC_SUBPATH', ''))
    if ts_full_path and os.path.exists(ts_full_path) and len(results) < max_results:
        for root, dirs, files in os.walk(ts_full_path):
            for f in files:
                if query in f.lower():
                    rel_path = os.path.relpath(os.path.join(root, f), ts_full_path)
                    results.append({
                        'name': f,
                        'collection': 'TS',
                        'relative_path': rel_path.replace('\\', '/'),
                        'full_path': os.path.join(root, f)
                    })
                    if len(results) >= max_results:
                        break
            if len(results) >= max_results:
                break

    def _title_key(name: str) -> str:
        base = os.path.splitext(name)[0]
        title = base.split('(')[0].strip()
        return title.casefold()

    def _sort_key(r: dict):
        name = r.get('name', '')
        name_key = name.casefold()
        # Posición del query dentro del nombre (si aparece antes, queda antes dentro del mismo grupo)
        pos = name_key.find(query)
        pos = pos if pos >= 0 else 10**9
        ext = os.path.splitext(name)[1].casefold()
        coll = r.get('collection', 'TS')
        coll_order = 0 if coll == 'FE' else 1
        rel = (r.get('relative_path') or '').casefold()
        return (_title_key(name), pos, name_key, ext, coll_order, rel)

    results.sort(key=_sort_key)

    return jsonify({'results': results, 'total': len(results)})

# ============== COPIAR A TEMP ==============

@app.route('/api/copy-to-temp', methods=['POST'])
def copy_to_temp():
    """Copia un archivo a la carpeta TEMP"""
    data = request.get_json()
    source_path = data.get('source_path', '')
    
    if not source_path or not os.path.exists(source_path):
        return jsonify({'success': False, 'error': 'Archivo no encontrado'})
    
    src_name = request.args.get('src', 'TEMP').upper()
    temp_path = get_stage_path(src_name)
    if not temp_path:
        return jsonify({'success': False, 'error': 'Carpeta TEMP no configurada'})
    
    try:
        os.makedirs(temp_path, exist_ok=True)
        filename = os.path.basename(source_path)
        dest_path = os.path.join(temp_path, filename)
        shutil.copy2(source_path, dest_path)
        return jsonify({'success': True, 'filename': filename})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/copy-to-conv', methods=['POST'])
def copy_to_conv():
    """Copia un archivo a la carpeta CONV"""
    data = request.get_json() or {}
    source_path = data.get('source_path', '')

    if not source_path or not os.path.exists(source_path):
        return jsonify({'success': False, 'error': 'Archivo no encontrado'})

    conv_path = CONFIG.get('CONV_PATH', '')
    if not conv_path:
        return jsonify({'success': False, 'error': 'Carpeta CONV no configurada'})

    try:
        os.makedirs(conv_path, exist_ok=True)
        filename = os.path.basename(source_path)
        dest_path = os.path.join(conv_path, filename)
        shutil.copy2(source_path, dest_path)
        return jsonify({'success': True, 'filename': filename})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})
# ============== UPDATE PACKAGE ==============

@app.route('/api/update/generate', methods=['POST'])
def generate_update_package():
    """
    Copia archivos de TEMP a UPDATES_TOSEC usando la misma lógica que la pestaña TEMP.
    Solo procesa archivos TOSEC válidos (sin .zip, .rar, etc.)
    """
    data = request.get_json() or {}
    target_collection = data.get('target_collection', 'TS')  # FE o TS
    selected_files = data.get('selected_files', None)
    
    # Verificar TEMP
    src_name = request.args.get('src', 'TEMP').upper()
    temp_path = get_stage_path(src_name)
    if not temp_path or not os.path.exists(temp_path):
        return jsonify({'success': False, 'error': f'Carpeta {src_name} no existe'})
    
    # Verificar UPDATES_TOSEC
    updates_base = CONFIG.get('UPDATES_TOSEC_PATH', r'C:\ZX\UPDATES_TOSEC')
    if not os.path.exists(updates_base):
        return jsonify({'success': False, 'error': f'Carpeta UPDATES_TOSEC no existe: {updates_base}'})
    
    results = []
    total_success = 0
    total_errors = 0

    def _unique_preserve(seq):
        seen = set()
        out = []
        for x in (seq or []):
            if not x:
                continue
            s = str(x)
            if s in seen:
                continue
            seen.add(s)
            out.append(s)
        return out

    if selected_files is not None:
        if not isinstance(selected_files, list):
            return jsonify({'success': False, 'error': 'selected_files debe ser una lista'}), 400
        files_to_process = _unique_preserve(selected_files)
    else:
        files_to_process = os.listdir(temp_path)

    # Procesar cada archivo en TEMP (solo archivos TOSEC válidos)
    for filename in files_to_process:
        file_path = os.path.join(temp_path, filename)
        if not os.path.isfile(file_path):
            if selected_files is not None:
                results.append({'filename': filename, 'success': False, 'error': 'Archivo no encontrado'})
                total_errors += 1
            continue
        
        ext = os.path.splitext(filename)[1].lower()
        # Solo procesar archivos TOSEC válidos (sin .zip ni otros comprimidos)
        if ext not in scanner.TOSEC_EXTENSIONS:
            continue
        
        try:
            # Obtener info TOSEC y rutas sugeridas (IGUAL que en scan_temp_files)
            tosec_info = scanner._parse_tosec_filename(filename)
            suggested_paths = scanner._suggest_destination(tosec_info, ext, filename)
            suggested_paths = _fix_suggested_paths_homebrew(tosec_info, filename, suggested_paths)
            
            # Obtener las rutas para la colección seleccionada
            paths_for_collection = suggested_paths.get(target_collection, [])
            
            if not paths_for_collection:
                results.append({
                    'filename': filename,
                    'success': False,
                    'error': f'No hay rutas sugeridas para {target_collection}'
                })
                total_errors += 1
                continue
            
            # Copiar a UPDATES_TOSEC usando la función del scanner
            copy_out = _copy_to_all_targets(file_path, 'UPD', target_collection, paths_for_collection)
            all_ok = (copy_out.get('total_ops', 0) > 0 and copy_out.get('ok_ops', 0) == copy_out.get('total_ops', 0))

            results.append({
                'filename': filename,
                'success': all_ok,
                'dest_paths': paths_for_collection,
                'copy_report': copy_out.get('copy_report', []),
                'ok_ops': copy_out.get('ok_ops', 0),
                'total_ops': copy_out.get('total_ops', 0),
            })

            if all_ok:
                total_success += 1
            else:
                total_errors += 1

                
        except Exception as e:
            results.append({
                'filename': filename,
                'success': False,
                'error': str(e)
            })
            total_errors += 1
    
    # Generar log de copias exitosas para Update# Generar log de copias exitosas para Update
    log_path = ""
    successful_copies = []
    for r in results:
        for line in (r.get('copy_report') or []):
            if isinstance(line, str) and line.startswith('✓'):
                successful_copies.append((r.get('filename', ''), line))
    
    if successful_copies:
        log_path = write_copy_log(f"UPD_{target_collection}", successful_copies)
    
    return jsonify({
        'success': True,
        'total_files': total_success,
        'total_errors': total_errors,
        'results': results,
        'target_collection': target_collection,
        'log_file': os.path.basename(log_path) if log_path else None
    })


@app.route('/api/update/preview', methods=['POST'])
def preview_update_package():
    """
    Muestra vista previa de los destinos antes de copiar (igual que TEMP muestra suggested_paths).
    Solo procesa archivos TOSEC válidos (sin .zip, .rar, etc.)
    """
    data = request.get_json()
    target_collection = data.get('target_collection', 'TS')
    
    src_name = request.args.get('src', 'TEMP').upper()
    temp_path = get_stage_path(src_name)
    if not temp_path or not os.path.exists(temp_path):
        return jsonify({'success': False, 'error': f'Carpeta {src_name} no existe'})
    
    updates_base = CONFIG.get('UPDATES_TOSEC_PATH', r'C:\ZX\UPDATES_TOSEC')
    if not os.path.exists(updates_base):
        return jsonify({'success': False, 'error': f'Carpeta UPDATES_TOSEC no existe: {updates_base}'})
    
    files_preview = []
    
    for filename in os.listdir(temp_path):
        file_path = os.path.join(temp_path, filename)
        if not os.path.isfile(file_path):
            continue
        
        ext = os.path.splitext(filename)[1].lower()
        # Solo procesar archivos TOSEC válidos (sin .zip ni otros comprimidos)
        if ext not in scanner.TOSEC_EXTENSIONS:
            continue
        
        try:
            tosec_info = scanner._parse_tosec_filename(filename)
            suggested_paths = scanner._suggest_destination(tosec_info, ext, filename)
            suggested_paths = _fix_suggested_paths_homebrew(tosec_info, filename, suggested_paths)
            paths_for_collection = suggested_paths.get(target_collection, [])
            
            files_preview.append({
                'filename': filename,
                'tosec_info': tosec_info,
                'dest_paths': paths_for_collection,
                'destinations_full': _build_destinations_full('UPD', target_collection, paths_for_collection),
                'has_destinations': len(paths_for_collection) > 0
            })
        except Exception as e:
            files_preview.append({
                'filename': filename,
                'tosec_info': None,
                'dest_paths': [],
                'has_destinations': False,
                'error': str(e)
            })
    
    return jsonify({
        'success': True,
        'files': files_preview,
        'target_collection': target_collection,
        'total_files': len(files_preview)
    })

# ============== BACKUP NAS ==============

@app.route('/api/backup/list-files')
def list_backup_files():
    backup_path = CONFIG['BACKUP_PATH']
    if not os.path.exists(backup_path):
        os.makedirs(backup_path, exist_ok=True)
        return jsonify({'files': [], 'path': backup_path})
    
    try:
        files = []
        for f in os.listdir(backup_path):
            fp = os.path.join(backup_path, f)
            if os.path.isfile(fp):
                files.append({'name': f, 'size': os.path.getsize(fp), 'modified': os.path.getmtime(fp)})
        files.sort(key=lambda x: x['name'])
        return jsonify({'files': files, 'path': backup_path})
    except Exception as e:
        return jsonify({'error': str(e), 'files': []})

@app.route('/api/backup/ftp-test', methods=['POST'])
def ftp_test_connection():
    import ftplib
    data = request.get_json()
    password = data.get('password')
    
    if not password:
        return jsonify({'success': False, 'error': 'Se requiere contraseña'}), 400
    
    try:
        ftp = ftplib.FTP_TLS()
        ftp.connect('revisteo.synology.me', 21, timeout=10)
        ftp.auth()
        ftp.prot_p()
        ftp.login('Flunky', password)
        
        try:
            ftp.cwd('/ZxTosec')
            folder_exists = True
            remote_files = ftp.nlst()
        except:
            folder_exists = False
            remote_files = []
        
        ftp.quit()
        return jsonify({'success': True, 'folder_exists': folder_exists, 'remote_files': remote_files})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/backup/ftp-upload-single', methods=['POST'])
def ftp_upload_single():
    import ftplib
    data = request.get_json()
    password = data.get('password')
    filename = data.get('filename')
    
    if not password or not filename:
        return jsonify({'success': False, 'error': 'Faltan parámetros'}), 400
    
    local_file = os.path.join(CONFIG['BACKUP_PATH'], filename)
    if not os.path.exists(local_file):
        return jsonify({'success': False, 'error': 'Archivo no encontrado'}), 404
    
    file_size = os.path.getsize(local_file)
    
    try:
        ftp = ftplib.FTP_TLS()
        ftp.connect('revisteo.synology.me', 21, timeout=30)
        ftp.auth()
        ftp.prot_p()
        ftp.login('Flunky', password)
        
        try:
            ftp.cwd('/ZxTosec')
        except:
            ftp.mkd('/ZxTosec')
            ftp.cwd('/ZxTosec')
        
        start_time = time.time()
        with open(local_file, 'rb') as f:
            ftp.storbinary(f'STOR {filename}', f)
        elapsed = time.time() - start_time
        
        remote_size = ftp.size(filename)
        ftp.quit()
        
        speed = (file_size / 1024 / 1024) / elapsed if elapsed > 0 else 0
        
        return jsonify({
            'success': True,
            'filename': filename,
            'size': file_size,
            'remote_size': remote_size,
            'elapsed_seconds': round(elapsed, 1),
            'speed_mbps': round(speed, 2),
            'verified': remote_size == file_size
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

# ============== MULTICOPIA NAVEGACIÓN (NUEVO ENDPOINT) ==============

@app.route('/api/multicopy/browse')
@app.route('/api/multicopy/browse/<path:full_path>')
def multicopy_browse(full_path=None):
    # Raíces permitidas para Multicopia (LOCAL + NAS)
    ver = str(CONFIG.get("VERSION") or "").strip()
    ts_sub = str(CONFIG.get("TS_TOSEC_SUBPATH") or "").strip()

    ROOT_PATHS = [
        CONFIG.get('FE_PATH', ''),
        CONFIG.get('TS_PATH', ''),  # raíz TS (sin TOSEC_v) - requerida por Multicopia
        os.path.join(CONFIG.get('TS_PATH', ''), ts_sub) if (CONFIG.get('TS_PATH') and ts_sub) else '',
        CONFIG.get('TEMP_PATH', ''),
        CONFIG.get('UPDATES_TOSEC_PATH', '')
    ]

    # Añadir mirrors NAS (sin TS_TOSEC_SUBPATH, tal y como se pide para Multicopia)
    try:
        for m in (_DEFAULT_MIRROR_BASES or []):
            base = (m.get("root") or "").strip()
            if not base or not ver:
                continue
            ROOT_PATHS.append(os.path.join(base, f"ZX_v{ver}_FE"))
            ROOT_PATHS.append(os.path.join(base, f"ZX_v{ver}_TS"))
    except Exception:
        pass

    ROOT_PATHS = [p for p in ROOT_PATHS if p]

    if full_path is None or full_path == 'ROOT':
        try:
            items = scanner.get_multicopy_roots()
            return jsonify(items)
        except Exception as e:
            return jsonify({'error': str(e)}), 500

    # Soporte de raíces virtuales (FE/TS => LOCAL + NAS)
    try:
        if getattr(scanner, "VROOT_FE", None) and full_path == scanner.VROOT_FE:
            return jsonify(scanner.get_multicopy_virtual_root("FE"))
        if getattr(scanner, "VROOT_TS", None) and full_path == scanner.VROOT_TS:
            return jsonify(scanner.get_multicopy_virtual_root("TS"))
    except Exception as e:
        return jsonify({'error': str(e)}), 500

    full_norm = os.path.normpath(full_path).lower()
    allowed_norm = [os.path.normpath(r).lower() for r in ROOT_PATHS]
    is_allowed = any(full_norm.startswith(root) for root in allowed_norm)

    if not is_allowed or not os.path.exists(full_path):
        return jsonify({'error': 'Ruta no permitida o no encontrada'}), 403

    try:
        if os.path.isdir(full_path):
            contents = scanner.get_folder_contents(full_path, fast_scan=True)
            return jsonify(contents)
        else:
            return jsonify({'error': 'No es un directorio'}), 400
    except Exception as e:
        return jsonify({'error': str(e)}), 500
@app.route('/api/emulator')
def emulator_page():
    """Abre el archivo directamente en un emulador de Windows"""
    file_path = request.args.get('path')
    
    if not file_path or not os.path.exists(file_path):
        return jsonify({'error': 'Archivo no encontrado'}), 404
    
    allowed_roots = [CONFIG['FE_PATH'], CONFIG['TS_PATH'], CONFIG['TEMP_PATH']]
    is_allowed = any(file_path.startswith(root) for root in allowed_roots)
    
    if not is_allowed:
        return jsonify({'error': 'Acceso denegado'}), 403
    
    # Intentar abrir con el programa predeterminado de Windows
    try:
        os.startfile(file_path)
        return jsonify({'success': True, 'message': f'Abriendo: {os.path.basename(file_path)}'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ============== CRC-32 (BÚSQUEDA) ==============

_crc_cache = {}
_crc_lock = threading.Lock()
_CRC_MAX_ITEMS = 20000

def _norm_abs(p: str) -> str:
    return os.path.normcase(os.path.abspath(os.path.normpath(p)))

def _is_under(path: str, root: str) -> bool:
    try:
        path_n = _norm_abs(path)
        root_n = _norm_abs(root)
        return os.path.commonpath([path_n, root_n]) == root_n
    except Exception:
        return False

def _allowed_crc_roots():
    roots = []
    fe = CONFIG.get('FE_PATH')
    if fe: roots.append(fe)
    temp = CONFIG.get('TEMP_PATH')
    if temp: roots.append(temp)
    upd = CONFIG.get('UPDATES_TOSEC_PATH')
    if upd: roots.append(upd)
    ts_full = os.path.join(CONFIG.get('TS_PATH', ''), CONFIG.get('TS_TOSEC_SUBPATH', ''))
    if ts_full: roots.append(ts_full)
    # normalizar y quitar duplicados
    out = []
    seen = set()
    for r in roots:
        rn = _norm_abs(r)
        if rn not in seen:
            out.append(rn)
            seen.add(rn)
    return out

def compute_crc32_hex(file_path: str) -> str:
    crc = 0
    with open(file_path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            crc = zlib.crc32(chunk, crc)
    return format(crc & 0xFFFFFFFF, '08X')

def get_real_case_path(path: str) -> str:
    """Devuelve la ruta con el *casing real* del sistema de archivos (Windows).

    Windows es case-insensitive, pero preserva mayúsculas/minúsculas. Esta función
    recorre componente a componente y recupera el nombre real desde el disco.
    """
    try:
        path = os.path.abspath(path)
        drive, tail = os.path.splitdrive(path)
        if not drive:
            return path

        cur = drive + os.sep
        parts = [p for p in tail.strip('\\/').split(os.sep) if p]

        for part in parts:
            try:
                entries = os.listdir(cur)
                match = next((e for e in entries if e.lower() == part.lower()), part)
            except Exception:
                match = part
            cur = os.path.join(cur, match)

        return cur
    except Exception:
        return path

# Alias por si en algún sitio se usa el nombre con typo
def get_real_case_patch(path: str) -> str:
    return get_real_case_path(path)

@app.route('/api/crc32', methods=['POST'])
def api_crc32():
    data = request.get_json(silent=True) or {}
    paths = data.get('paths') or []
    if not isinstance(paths, list):
        return jsonify({'results': {}, 'errors': {'_': 'paths debe ser una lista'}}), 400

    roots = _allowed_crc_roots()
    results = {}
    errors = {}

    for p in paths[:2000]:  # hard limit defensivo
        try:
            if not p or not isinstance(p, str):
                continue

            # seguridad: solo permitir dentro de raíces conocidas
            p_abs = _norm_abs(p)
            if not any(os.path.commonpath([p_abs, r]) == r for r in roots):
                errors[p] = "Ruta fuera de raíces permitidas"
                continue

            if not os.path.exists(p_abs) or not os.path.isfile(p_abs):
                errors[p] = "Archivo no existe"
                continue

            st = os.stat(p_abs)
            key = (p_abs, st.st_size, int(st.st_mtime))

            with _crc_lock:
                cached = _crc_cache.get(key)
            if cached:
                results[p] = cached
                continue

            crc_hex = compute_crc32_hex(p_abs)

            with _crc_lock:
                _crc_cache[key] = crc_hex
                # limpieza simple si crece mucho
                if len(_crc_cache) > _CRC_MAX_ITEMS:
                    # borrar ~10% (orden no garantizado, pero suficiente)
                    for k in list(_crc_cache.keys())[: max(1, _CRC_MAX_ITEMS // 10)]:
                        _crc_cache.pop(k, None)

            results[p] = crc_hex
        except Exception as e:
            errors[p] = str(e)

    return jsonify({'results': results, 'errors': errors})


# ============== REEMPLAZO MASIVO POR CRC (MISMO NOMBRE) ==============

def _path_label_and_root(p_abs: str):
    # Devuelve (label, root) según la raíz en la que cae el path (FE/TS/TEMP/UPD).
    fe = CONFIG.get('FE_PATH')
    ts_full = os.path.join(CONFIG.get('TS_PATH', ''), CONFIG.get('TS_TOSEC_SUBPATH', ''))
    temp = CONFIG.get('TEMP_PATH')
    upd = CONFIG.get('UPDATES_TOSEC_PATH')

    if fe and _is_under(p_abs, fe):
        return ("FE", _norm_abs(fe))
    if ts_full and _is_under(p_abs, ts_full):
        return ("TS", _norm_abs(ts_full))
    if temp and _is_under(p_abs, temp):
        return ("TEMP", _norm_abs(temp))
    if upd and _is_under(p_abs, upd):
        return ("UPD", _norm_abs(upd))
    return ("OTHER", "")

@app.route('/api/replace-crc-same-name', methods=['POST'])
def api_replace_crc_same_name():
    """
    Sobrescribe (copia) el contenido de source_path sobre múltiples target_paths,
    SOLO si el nombre de archivo (basename) coincide. Opcionalmente hace backup.
    """
    data = request.get_json(silent=True) or {}
    source_path = data.get('source_path')
    target_paths = data.get('target_paths') or []
    backup = bool(data.get('backup', True))

    if not source_path or not isinstance(source_path, str):
        return jsonify({'success': False, 'error': 'source_path requerido'}), 400
    if not isinstance(target_paths, list) or len(target_paths) == 0:
        return jsonify({'success': False, 'error': 'target_paths debe ser una lista no vacía'}), 400

    roots = _allowed_crc_roots()

    src = _norm_abs(source_path)
    if not any(os.path.commonpath([src, r]) == r for r in roots):
        return jsonify({'success': False, 'error': 'source_path fuera de raíces permitidas'}), 403
    if not os.path.exists(src) or not os.path.isfile(src):
        return jsonify({'success': False, 'error': 'source_path no existe'}), 404

    base = os.path.basename(src)

    ok_targets = []
    errors = {}

    for p in target_paths[:5000]:  # hard limit defensivo
        try:
            if not p or not isinstance(p, str):
                continue
            pn = _norm_abs(p)

            if not any(os.path.commonpath([pn, r]) == r for r in roots):
                errors[p] = "Ruta fuera de raíces permitidas"
                continue
            if not os.path.exists(pn) or not os.path.isfile(pn):
                errors[p] = "Archivo no existe"
                continue
            if os.path.basename(pn) != base:
                errors[p] = "Nombre de archivo distinto (solo se permite mismo nombre)"
                continue

            ok_targets.append(pn)
        except Exception as e:
            errors[p] = str(e)

    if not ok_targets:
        return jsonify({'success': False, 'error': 'No hay targets válidos', 'errors': errors}), 400

    backup_root = CONFIG.get('BACKUP_PATH') if backup else None
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    replaced = []
    backups = {}

    for t in ok_targets:
        try:
            if backup_root:
                label, root = _path_label_and_root(t)
                # Respetar mayúsculas/minúsculas reales en el backup
                t_real = get_real_case_path(t)
                root_real = get_real_case_path(root) if root else ''
                try:
                    rel = os.path.relpath(t_real, root_real) if root_real else os.path.basename(t_real)
                except Exception:
                    rel = os.path.basename(t_real)

                bpath = os.path.join(backup_root, "crc_replace", ts, label, rel)
                os.makedirs(os.path.dirname(bpath), exist_ok=True)
                shutil.copy2(t_real, bpath)
                backups[t] = bpath

            # Sobrescribir
            shutil.copy2(src, t)
            replaced.append(t)
        except Exception as e:
            errors[t] = str(e)

    return jsonify({
        'success': True,
        'source': src,
        'replaced': replaced,
        'backups': backups,
        'errors': errors
    })




# =========================
# SUSTITUIR (reemplazo masivo por nombre)
# =========================

def _is_safe_filename_only(name: str) -> bool:
    """Permite solo un nombre de archivo (sin rutas)."""
    if not name or not isinstance(name, str):
        return False
    # sin separadores de ruta
    if any(sep in name for sep in ['\\', '/']):
        return False
    # evitar nombres raros
    name = name.strip()
    if name in ('.', '..'):
        return False
    return True

def _allowed_substitute_target_roots():
    roots = []
    fe = CONFIG.get('FE_PATH')
    if fe: roots.append(_norm_abs(fe))
    ts_full = os.path.join(CONFIG.get('TS_PATH', ''), CONFIG.get('TS_TOSEC_SUBPATH', ''))
    if ts_full: roots.append(_norm_abs(ts_full))
    # quitar duplicados
    out = []
    seen = set()
    for r in roots:
        if r and r not in seen:
            out.append(r)
            seen.add(r)
    return out

def _find_files_by_exact_name(root_dir: str, target_name: str) -> list[str]:
    """Busca recursivamente archivos cuyo basename coincide (case-insensitive en Windows)."""
    matches = []
    try:
        tgt = target_name.lower()
        for base, _, files in os.walk(root_dir):
            for fn in files:
                if fn.lower() == tgt:
                    matches.append(_norm_abs(os.path.join(base, fn)))
    except Exception:
        pass
    return matches

def _write_substitute_log(entries: list[dict], temp_dir: str) -> tuple[str, str]:
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    log_filename = f"SUBSTITUTE_{ts}.txt"
    log_path = os.path.join(temp_dir, log_filename)

    lines = []
    lines.append(f"# ZX Organizer - Log Sustituir")
    lines.append(f"# Fecha: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append("")

    for e in entries:
        lines.append(f"Destino: {e.get('target','')}")
        if e.get('output') and e.get('output') != e.get('target'):
            lines.append(f"Salida:  {e.get('output','')}")
        lines.append(f"Origen:  {e.get('source','')}")
        if e.get('backup'):
            lines.append(f"Backup:  {e.get('backup')}")
        if e.get('backup_existing_output'):
            lines.append(f"Backup salida previa: {e.get('backup_existing_output')}")
        if e.get('success'):
            lines.append("Resultado: OK")
        else:
            lines.append(f"Resultado: ERROR - {e.get('error','')}")
        lines.append("")

    log_text = "\n".join(lines)
    try:
        os.makedirs(temp_dir, exist_ok=True)
        with open(log_path, 'w', encoding='utf-8') as f:
            f.write(log_text)
    except Exception as ex:
        print(f"[SUBSTITUTE LOG ERROR] {ex}")
        return "", log_text

    return log_path, log_text


def _ensure_writable(path: str) -> None:
    """Intenta quitar el atributo de solo-lectura.

    En colecciones TOSEC es frecuente que los ficheros estén marcados como Read-only.
    El backup (lectura) funciona, pero la sustitución (escritura) falla.
    """
    try:
        mode = os.stat(path).st_mode
        os.chmod(path, mode | stat.S_IWRITE)
    except Exception:
        pass


@app.route('/api/substitute/find', methods=['GET'])
def api_substitute_find():
    """
    Devuelve todas las rutas en FE/TS donde existe un archivo con nombre EXACTO.
    """
    name = request.args.get('name', '').strip()
    if not _is_safe_filename_only(name):
        return jsonify({'success': False, 'error': 'Nombre de archivo inválido'}), 400

    roots = _allowed_substitute_target_roots()
    found = []
    for r in roots:
        found.extend(_find_files_by_exact_name(r, name))

    # quitar duplicados
    found = sorted(list(dict.fromkeys(found)))

    # enriquecer con colección/relativa
    out = []
    for p in found:
        label, root = _path_label_and_root(p)
        # en este flujo solo debería salir FE/TS
        root_real = get_real_case_path(root) if root else ''
        p_real = get_real_case_path(p)
        try:
            rel = os.path.relpath(p_real, root_real) if root_real else os.path.basename(p_real)
        except Exception:
            rel = os.path.basename(p_real)

        out.append({
            'collection': label,
            'relative_path': rel,
            'full_path': p_real,
        })

    return jsonify({'success': True, 'name': name, 'count': len(out), 'results': out})


@app.route('/api/substitute/run', methods=['POST'])
def api_substitute_run():
    """
    Sustituye todos los archivos destino (por nombre o por lista)
    con el contenido de source_path.

    Comportamiento:
      - Si el nombre del fichero origen (en TEMP, por ejemplo) es distinto al del destino,
        se BORRA el destino y se copia el origen en el mismo directorio usando el nombre
        del origen. Esto permite eliminar sufijos como "[m tzxtools]" y dejar el nombre limpio.

    Backup:
      - Siempre se hace copia del fichero destino ORIGINAL.
      - Si ya existe un fichero con el nombre de salida (mismo nombre que el origen) en ese
        directorio, también se respalda antes de sobrescribir.
    Log:
      - Se genera en TEMP.
    """
    data = request.get_json(silent=True) or {}
    target_name = (data.get('target_name') or '').strip()
    source_path = data.get('source_path')
    target_paths = data.get('target_paths') or []
    backup = bool(data.get('backup', True))
    overwrite_existing = bool(data.get('overwrite_existing', True))

    if not _is_safe_filename_only(target_name):
        return jsonify({'success': False, 'error': 'target_name inválido (debe ser solo nombre de archivo)'}), 400
    if not source_path or not isinstance(source_path, str):
        return jsonify({'success': False, 'error': 'source_path requerido'}), 400

    # Validar origen en raíces permitidas (TEMP/FE/TS/UPD)
    roots_src = _allowed_crc_roots()
    src = _norm_abs(source_path)
    if not any(os.path.commonpath([src, r]) == r for r in roots_src):
        return jsonify({'success': False, 'error': 'source_path fuera de raíces permitidas'}), 403
    if not os.path.exists(src) or not os.path.isfile(src):
        return jsonify({'success': False, 'error': 'source_path no existe'}), 404

    # Importante: preservar mayúsculas/minúsculas del nombre del origen.
    # En Windows el FS es case-insensitive; si el frontend envía la ruta en minúsculas,
    # os.path.basename(src) también quedaría en minúsculas y crearíamos el archivo así.
    # Por eso derivamos el nombre desde la ruta con el caso real en disco.
    src_real = get_real_case_path(src)
    src_base = os.path.basename(src_real)

    # Determinar targets: si vienen, validar; si no, buscar por nombre
    roots_tgt = _allowed_substitute_target_roots()
    ok_targets = []
    errors = {}

    if isinstance(target_paths, list) and len(target_paths) > 0:
        for p in target_paths[:8000]:
            try:
                if not p or not isinstance(p, str):
                    continue
                pn = _norm_abs(p)
                if not any(os.path.commonpath([pn, r]) == r for r in roots_tgt):
                    errors[p] = "Ruta fuera de FE/TS"
                    continue
                if not os.path.exists(pn) or not os.path.isfile(pn):
                    errors[p] = "Archivo no existe"
                    continue
                if os.path.basename(pn).lower() != target_name.lower():
                    errors[p] = "Nombre no coincide con target_name"
                    continue
                ok_targets.append(pn)
            except Exception as e:
                errors[p] = str(e)
    else:
        for r in roots_tgt:
            ok_targets.extend(_find_files_by_exact_name(r, target_name))

    # quitar duplicados
    ok_targets = sorted(list(dict.fromkeys(ok_targets)))

    if not ok_targets:
        return jsonify({'success': False, 'error': 'No se encontraron destinos para sustituir', 'errors': errors}), 400

    backup_root = CONFIG.get('BACKUP_PATH') if backup else None
    out_dir = CONFIG.get('CONV_PATH', '')
    temp_dir = CONFIG.get('TEMP_PATH', '')
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    replaced = []
    actions = []
    backups = {}
    entry_log = []

    try:
        src_size = os.path.getsize(src_real)
    except Exception:
        src_size = None

    for t in ok_targets:
        t_real = get_real_case_path(t)
        ent = {
            'target': t_real,
            'source': src_real,
        }
        try:
            # Directorio del destino y ruta de salida con el nombre del origen
            dest_dir = os.path.dirname(t_real)
            # out_path puede no existir todavía: no usar get_real_case_path aquí para evitar alterar el caso.
            out_path = os.path.join(dest_dir, src_base)
            ent['output'] = out_path

            if backup_root:
                label, root = _path_label_and_root(t)
                # t_real ya calculado arriba
                root_real = get_real_case_path(root) if root else ''
                try:
                    rel = os.path.relpath(t_real, root_real) if root_real else os.path.basename(t_real)
                except Exception:
                    rel = os.path.basename(t_real)

                bpath = os.path.join(backup_root, "substitute", ts, label, rel)
                os.makedirs(os.path.dirname(bpath), exist_ok=True)
                shutil.copy2(t_real, bpath)
                backups[t] = bpath
                ent['backup'] = bpath

                # Si ya existe el fichero de salida (mismo nombre que el origen) y es distinto del destino actual,
                # respaldarlo también.
                try:
                    if out_path.lower() != t_real.lower() and os.path.exists(out_path) and os.path.isfile(out_path):
                        label2, root2 = _path_label_and_root(out_path)
                        root2_real = get_real_case_path(root2) if root2 else ''
                        try:
                            rel2 = os.path.relpath(out_path, root2_real) if root2_real else os.path.basename(out_path)
                        except Exception:
                            rel2 = os.path.basename(out_path)
                        bpath2 = os.path.join(backup_root, "substitute_existing", ts, label2, rel2)
                        os.makedirs(os.path.dirname(bpath2), exist_ok=True)
                        shutil.copy2(out_path, bpath2)
                        ent['backup_existing_output'] = bpath2
                except Exception:
                    pass

            # Si existe el out_path y se permite sobreescritura, eliminarlo (tras quitar read-only)
            if out_path.lower() != t_real.lower() and os.path.exists(out_path):
                if not overwrite_existing:
                    raise Exception(f"Ya existe el archivo de salida: {out_path}")
                _ensure_writable(out_path)
                try:
                    os.remove(out_path)
                except Exception:
                    # si no se puede borrar, intentaremos copiar encima igualmente
                    pass

            # Quitar read-only del destino original y borrarlo
            _ensure_writable(t_real)
            try:
                os.remove(t_real)
            except Exception:
                # si no se puede borrar, intentaremos copiar encima (caso nombres iguales)
                pass

            # Copiar usando el nombre del origen (puede ser el mismo que el destino)
            shutil.copy2(src_real, out_path)

            # Verificación ligera (existencia y, si se puede, tamaño)
            if not os.path.exists(out_path):
                raise Exception(f"No se creó el archivo de salida: {out_path}")
            if src_size is not None:
                try:
                    out_size = os.path.getsize(out_path)
                    if out_size != src_size:
                        raise Exception(f"Tamaño distinto tras copia (src={src_size}, out={out_size})")
                except Exception as _ex:
                    # si falla la lectura de tamaño, no bloquear
                    pass

            replaced.append(out_path)
            actions.append({
                'old': t_real,
                'new': out_path,
            })
            ent['success'] = True
        except Exception as e:
            errors[t] = str(e)
            ent['success'] = False
            ent['error'] = str(e)
        entry_log.append(ent)

    log_path, log_text = ("", "")
    if temp_dir:
        log_path, log_text = _write_substitute_log(entry_log, temp_dir)

    return jsonify({
        'success': len(errors) == 0,
        'feature_flags': FEATURE_FLAGS,
        'target_name': target_name,
        'source': src_real,
        'found': len(ok_targets),
        'replaced': replaced,
        'actions': actions,
        'backups': backups,
        'errors': errors,
        'log_path': log_path,
        'log_text': log_text,
    })


# ============== BORRADO MASIVO (CON BACKUP) ==============

@app.route('/api/delete-files-batch', methods=['POST'])
def api_delete_files_batch():
    """
    Borra un conjunto de archivos (paths absolutos) dentro de raíces permitidas.
    Si backup=True, hace copia previa en BACKUP_PATH/delete_batch/<timestamp>/<label>/<relpath>
    Respetando mayúsculas/minúsculas reales en el backup.
    """
    data = request.get_json(silent=True) or {}
    paths = data.get('paths') or []
    backup = bool(data.get('backup', True))

    if not isinstance(paths, list) or len(paths) == 0:
        return jsonify({'success': False, 'error': 'paths debe ser una lista no vacía'}), 400

    roots = _allowed_crc_roots()

    ok_targets = []
    errors = {}

    for p in paths[:8000]:  # hard limit defensivo
        try:
            if not p or not isinstance(p, str):
                continue
            pn = _norm_abs(p)
            if not any(os.path.commonpath([pn, r]) == r for r in roots):
                errors[p] = "Ruta fuera de raíces permitidas"
                continue
            if not os.path.exists(pn) or not os.path.isfile(pn):
                errors[p] = "Archivo no existe"
                continue
            ok_targets.append(pn)
        except Exception as e:
            errors[p] = str(e)

    if not ok_targets:
        return jsonify({'success': False, 'error': 'No hay archivos válidos', 'errors': errors}), 400

    backup_root = CONFIG.get('BACKUP_PATH') if backup else None
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')

    deleted = []
    backups = {}

    for t in ok_targets:
        try:
            if backup_root:
                label, root = _path_label_and_root(t)
                t_real = get_real_case_path(t)
                root_real = get_real_case_path(root) if root else ''
                try:
                    rel = os.path.relpath(t_real, root_real) if root_real else os.path.basename(t_real)
                except Exception:
                    rel = os.path.basename(t_real)

                bpath = os.path.join(backup_root, "delete_batch", ts, label, rel)
                os.makedirs(os.path.dirname(bpath), exist_ok=True)
                shutil.copy2(t_real, bpath)
                backups[t] = bpath

            os.remove(t)
            deleted.append(t)
        except Exception as e:
            errors[t] = str(e)

    return jsonify({
        'success': True,
        'deleted': deleted,
        'backups': backups,
        'errors': errors
    })




# =========================
# DESTINOS ESPECIALES (pestaña "Especiales")
# =========================
from smart_routes import init_smart, mark_dirty as smart_mark_dirty
init_smart(app, {
    "CONFIG": CONFIG,
    "get_collection_base_path": get_collection_base_path,
    "get_stage_path": get_stage_path,
    "mirror_targets": _mirror_targets,
    "settings_path": _settings_path,
    "tosec_extensions": scanner.TOSEC_EXTENSIONS,
})

# =========================
# NOVEDADES DE ITCH.IO (pestaña "Novedades")
# =========================
from novedades_routes import init_news
init_news(app, {
    "CONFIG": CONFIG,
    "settings_path": _settings_path,
    "get_scanner": lambda: scanner,
})

# =========================
# NOVEDADES DE VTRD.IN (pestaña "VTRD")
# =========================
from vtrd_routes import init_vtrd
init_vtrd(app, {
    "CONFIG": CONFIG,
    "settings_path": _settings_path,
})


def _auto_open_browser(port: int, debug: bool) -> None:
    """Abre el navegador automáticamente (por defecto) para que parezca una app.
    Desactiva con ZX_NO_BROWSER=1.
    """
    if os.getenv("ZX_NO_BROWSER", "").strip().lower() in ("1", "true", "yes", "y", "on"):
        return

    # Evitar doble apertura cuando debug=True (reloader de Werkzeug)
    if debug and os.environ.get("WERKZEUG_RUN_MAIN") != "true":
        return

    url = f"http://127.0.0.1:{port}"
    try:
        import webbrowser
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    except Exception:
        pass


if __name__ == '__main__':
    port = int(os.getenv("ZX_PORT", "5000"))

    # Debug: en .exe mejor OFF (evita reloader/doble proceso). Se puede forzar con ZX_DEBUG=1.
    # Depuración APAGADA salvo que se pida con ZX_DEBUG=1 (su consola permite ejecutar código).
    debug = os.getenv("ZX_DEBUG", "0").strip().lower() in ("1", "true", "yes", "y", "on")
    # Solo accesible desde este PC. Para abrirlo desde otro aparato de casa: ZX_HOST=0.0.0.0
    host = os.getenv("ZX_HOST", "127.0.0.1").strip() or "127.0.0.1"

    print("=" * 60)
    print("🎮 ZX SPECTRUM TOSEC ORGANIZER")
    print("=" * 60)
    print(f"FE: {CONFIG['FE_PATH']}")
    print(f"TS: {CONFIG['TS_PATH']}/{CONFIG['TS_TOSEC_SUBPATH']}")
    print(f"TEMP: {CONFIG['TEMP_PATH']}")
    print(f"BACKUP: {CONFIG['BACKUP_PATH']}")
    print(f"FRONTEND_DIR: {FRONTEND_DIR}")
    print("")
    print(f"🌐 http://localhost:{port}")
    print("=" * 60)

    _auto_open_browser(port, debug)
    app.run(debug=debug, host=host, port=port)