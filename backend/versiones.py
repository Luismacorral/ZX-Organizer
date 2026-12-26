# -*- coding: utf-8 -*-
r"""
Encuentra las carpetas de la colección aunque cambie la versión en su nombre
(ZX_v41.11_FE -> ZX_v41.12_FE, ZX_v41.12_TS\TOSEC_v41.12...).

Se usa para las copias (NAS, pendrive, H:) y desde los .bat:

  python versiones.py FE "H:\Spectrum"   -> H:\Spectrum\ZX_v41.12_FE   (vacío si no hay)
  python versiones.py TS "H:\Spectrum"   -> H:\Spectrum\ZX_v41.12_TS\TOSEC_v41.12
  python versiones.py VER                -> 41.12  (la versión de C:)
"""
from __future__ import annotations

import os
import re
import sys
from typing import List, Optional, Tuple

_RE = {
    "FE": re.compile(r"^ZX_v(\d+(?:\.\d+)*)_FE$", re.I),
    "TS": re.compile(r"^ZX_v(\d+(?:\.\d+)*)_TS$", re.I),
    "TOSEC": re.compile(r"^TOSEC_v(\d+(?:\.\d+)*)$", re.I),
}


def ver_key(v: str) -> Tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v or ""))


def _versioned_children(root: str, kind: str) -> List[Tuple[str, str]]:
    """[(versión, nombre real)] de las subcarpetas de root con ese patrón."""
    out = []
    try:
        for n in os.listdir(root):
            m = _RE[kind].match(n)
            if m and os.path.isdir(os.path.join(root, n)):
                out.append((m.group(1), n))
    except OSError:
        pass
    return out


def _pick(root: str, kind: str, ver: Optional[str]) -> Optional[str]:
    """La de esa versión si existe; si no, la de versión más alta que haya."""
    found = _versioned_children(root, kind)
    if not found:
        return None
    if ver:
        for v, n in found:
            if v == ver:
                return os.path.normpath(os.path.join(root, n))
    v, n = max(found, key=lambda x: ver_key(x[0]))
    return os.path.normpath(os.path.join(root, n))


def resolve(root: str, coll: str, ver: Optional[str] = None, with_tosec_sub: bool = True) -> Optional[str]:
    """Carpeta de FE o TS (con TOSEC_vX dentro, para TS) bajo root, o None si no hay."""
    coll = (coll or "").upper()
    base = _pick(root, coll, ver)
    if not base:
        return None
    if coll == "TS" and with_tosec_sub:
        v = _RE["TS"].match(os.path.basename(base)).group(1)
        sub = _pick(base, "TOSEC", v)
        return os.path.normpath(sub or base)
    return base


def local_version() -> Optional[str]:
    root = os.environ.get("ZX_ROOT") or r"C:\ZX\TOSEC"
    fe = {v for v, _ in _versioned_children(root, "FE")}
    ts = {v for v, _ in _versioned_children(root, "TS")}
    both = sorted(fe & ts, key=ver_key) or sorted(fe | ts, key=ver_key)
    return both[-1] if both else None


if __name__ == "__main__":
    a = sys.argv[1:]
    if a and a[0].upper() == "VER":
        print(local_version() or "")
    elif len(a) >= 2:
        print(resolve(a[1], a[0], local_version()) or "")
    else:
        print(__doc__)
