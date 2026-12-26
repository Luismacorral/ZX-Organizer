# -*- coding: utf-8 -*-
"""
finder.py — Catálogo y búsqueda para la pestaña "Buscador".

Catálogo: una entrada por nombre de archivo, con dónde está en
  FE: 00 TOSEC ALL/ALFABETO TOSEC   (una copia de cada archivo)
  TS: 00 CARPETAS                   (la colección TS completa)
Búsqueda por autor/editor, título, año (o rango), etiquetas (128K)(ES), marcas [MOD],
formato... combinables.
"""
from __future__ import annotations

import gzip
import json
import os
import re
import time
from typing import Any, Dict, Iterable, List, Optional

import smart_dest as sd

FE_SOURCE = "00 TOSEC ALL/ALFABETO TOSEC"
TS_SOURCE = "00 CARPETAS"
EXTS = sd.SPECTRUM_EXT


def _norm_text(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", sd.strip_accents(s or "").lower()).strip()


class Catalog:
    def __init__(self) -> None:
        self.items: List[Dict[str, Any]] = []     # {n, fe, ts}
        self.built_at: float = 0
        self._rows: List[Dict[str, Any]] = []     # campos preparados para buscar
        self._by_name: Dict[str, Dict[str, Any]] = {}

    # ---------- construcción ----------
    def build(self, bases: Dict[str, str]) -> None:
        by_name: Dict[str, Dict[str, Any]] = {}
        for coll, src in (("FE", FE_SOURCE), ("TS", TS_SOURCE)):
            base = bases.get(coll)
            top = os.path.join(base, *src.split("/")) if base else ""
            if not top or not os.path.isdir(top):
                continue
            key = coll.lower()
            for root, _dirs, files in os.walk(top):
                rel = os.path.relpath(root, base).replace("\\", "/")
                for f in files:
                    if os.path.splitext(f)[1].lower() not in EXTS:
                        continue
                    e = by_name.setdefault(f.lower(), {"n": f})
                    e.setdefault(key, rel)   # si hay repetidos, el primero
        self.items = sorted(by_name.values(), key=lambda x: x["n"].lower())
        self.built_at = time.time()
        self._prepare()

    def _prepare(self) -> None:
        rows = []
        for it in self.items:
            info = sd.parse_name(it["n"])
            years = sorted({int(y) for y in re.findall(r"(?:19|20)\d{2}", info.get("date") or "")})
            rows.append({
                "it": it,
                "title": info.get("title") or it["n"],
                "t": _norm_text(info.get("title_full") or it["n"]),
                "pubs": info.get("pubs") or [],
                "p": [_norm_text(p) for p in (info.get("pubs") or [])],
                "years": years,
                "date": info.get("date") or "",
                "tags": [_norm_text(t) for t in info.get("tags") or []],
                "flags": [_norm_text(f) for f in info.get("flags") or []],
                "raw_tags": info.get("tags") or [],
                "raw_flags": info.get("flags") or [],
                "ext": os.path.splitext(it["n"])[1].lower(),
                "all": _norm_text(it["n"]),
            })
        self._rows = rows
        self._by_name = {r["it"]["n"].lower(): r["it"] for r in rows}

    # ---------- disco ----------
    def save(self, path: str) -> None:
        tmp = path + ".tmp"
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump({"built_at": self.built_at, "items": self.items}, f, ensure_ascii=False)
        os.replace(tmp, path)

    def load(self, path: str) -> bool:
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                d = json.load(f)
            self.items = d["items"]
            self.built_at = d.get("built_at", 0)
            self._prepare()
            return True
        except Exception:
            return False

    def stats(self) -> Dict[str, Any]:
        return {"total": len(self.items),
                "fe": sum(1 for i in self.items if "fe" in i),
                "ts": sum(1 for i in self.items if "ts" in i),
                "built_at": self.built_at}

    def lookup(self, name: str) -> Optional[Dict[str, Any]]:
        return getattr(self, "_by_name", {}).get((name or "").lower())

    # ---------- búsqueda ----------
    def search(self, q: Dict[str, Any], limit: int = 3000) -> Dict[str, Any]:
        """q: {autor, titulo, anio, etiqueta, marca, texto, formatos:[...], coleccion: 'FE'|'TS'|''}"""
        def words(s):
            return [w for w in _norm_text(s or "").split(" ") if w]

        autor, titulo, etiq, marca, texto = (words(q.get(k)) for k in ("autor", "titulo", "etiqueta", "marca", "texto"))
        y0 = y1 = None
        anio = (q.get("anio") or "").strip()
        if anio:
            m = re.match(r"^\s*(\d{4})\s*(?:-\s*(\d{4}))?\s*$", anio)
            if m:
                y0 = int(m.group(1))
                y1 = int(m.group(2) or m.group(1))
        formatos = {("." + f.lower().lstrip(".")) for f in (q.get("formatos") or []) if f}
        coll = (q.get("coleccion") or "").upper()
        if not any([autor, titulo, etiq, marca, texto, y0, formatos]):
            return {"total": 0, "results": [], "truncated": False, "empty_query": True}

        def has_all(ws, hay):
            return all(any(w in h for h in hay) for w in ws)

        out, total = [], 0
        for r in self._rows:
            if formatos and r["ext"] not in formatos:
                continue
            if coll == "FE" and "fe" not in r["it"]:
                continue
            if coll == "TS" and "ts" not in r["it"]:
                continue
            if autor and not any(all(w in p for w in autor) for p in r["p"]):
                continue
            if titulo and not all(w in r["t"] for w in titulo):
                continue
            if y0 is not None and not any(y0 <= y <= y1 for y in r["years"]):
                continue
            if etiq and not has_all(etiq, r["tags"]):
                continue
            if marca and not has_all(marca, r["flags"]):
                continue
            if texto and not all(w in r["all"] for w in texto):
                continue
            total += 1
            if len(out) < limit:
                it = r["it"]
                out.append({
                    "name": it["n"], "title": r["title"], "pubs": r["pubs"], "date": r["date"],
                    "tags": r["raw_tags"], "flags": r["raw_flags"], "ext": r["ext"],
                    "fe": "fe" in it, "ts": "ts" in it,
                    "fe_dir": it.get("fe"), "ts_dir": it.get("ts"),
                })
        return {"total": total, "results": out, "truncated": total > len(out)}

    def suggest_authors(self, prefix: str, limit: int = 30) -> List[Dict[str, Any]]:
        """Autores/editores que contienen el texto, con nº de archivos (para autocompletar)."""
        ws = [w for w in _norm_text(prefix).split(" ") if w]
        if not ws:
            return []
        cnt: Dict[str, int] = {}
        shown: Dict[str, str] = {}
        for r in self._rows:
            for raw, p in zip(r["pubs"], r["p"]):
                if all(w in p for w in ws):
                    cnt[p] = cnt.get(p, 0) + 1
                    shown.setdefault(p, raw)
        best = sorted(cnt.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
        return [{"name": shown[k], "n": v} for k, v in best]
