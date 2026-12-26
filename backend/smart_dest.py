# -*- coding: utf-8 -*-
"""
smart_dest.py — Destinos especiales "inteligentes" para ZX Organizer.

Aprende de la propia colección dónde van los archivos en las carpetas especiales
(AUTORES, COMPAÑIAS, CONCURSOS, SELECCIONES, CLONES & SAGAS, TOPS...) y propone:

  1. SUSTITUCIONES: "Juego v1.1 (...)" ya está en carpetas especiales y llega
     "Juego v1.3.1 (...)": propone sustituir la vieja por la nueva en todos esos
     sitios (FE y TS).
  2. AÑADIDOS: reglas aprendidas a partir de lo que ya tienes colocado
     (p. ej. "el 92% de los juegos del editor X están en AUTORES/X").
  3. ESPEJO FE -> TS: lo que está en una carpeta especial de FE y falta en TS.

No depende de Flask: app.py lo envuelve con endpoints.
"""
from __future__ import annotations

import difflib
import gzip
import json
import os
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Configuración por defecto (se puede sobrescribir con smart_config.json)
# ---------------------------------------------------------------------------

SPECTRUM_EXT = {
    ".tap", ".tzx", ".z80", ".sna", ".dsk", ".trd", ".scl", ".img", ".zip",
    ".rom", ".pzx", ".hdf", ".mgt", ".slt", ".szx", ".csw", ".mdr",
}

TS_TYPE = {
    ".tap": "TAPs", ".tzx": "TZXs", ".z80": "Z80s", ".sna": "SNAs",
    ".dsk": "DISCOS", ".trd": "DISCOS", ".scl": "DISCOS", ".mgt": "DISCOS",
}

DEFAULT_CONFIG: Dict[str, Any] = {
    # Prefijos de carpetas especiales -> profundidad de la "categoría".
    # Gana el prefijo más largo. La categoría es la carpeta que representa una
    # decisión tuya (AUTORES/MOJON TWINS, TEMATICAS/PLATAFORMAS, TOPS/TOP 100 WOS...).
    "special_prefixes": {
        "FE": {
            "02 CLASICOS/AUTORES": 3,
            "02 CLASICOS/COMPAÑIAS": 4,
            "02 CLASICOS/SELECCION CLASICOS": 2,
            "03 HOMEBREW/AUTORES": 3,
            "03 HOMEBREW/CONCURSOS HOMEBREW": 3,
            "03 HOMEBREW/SELECCION HOMEBREW": 2,
            "04 COLECCIONES DISCO": 2,
            "05 SELECCIONES": 3,
            "05 SELECCIONES/DEMO GAMES": 2,
            "05 SELECCIONES/_BORIEL BASIC GAMES": 2,
            "05 SELECCIONES/_SUPER SELECTION": 2,
            "05 SELECCIONES/_RGS v1.0 COMPILATION": 2,
            "05 SELECCIONES/_SPECTRUM PACKS": 2,
            "06 CLONES & SAGAS": 3,
            "07 REVISTAS": 2,
            "08 TOPS": 2,
            "09 MISC": 2,
            "10 APPS ZX": 2,
            "11 DEMOSCENE": 2,
            "12 MAPAS": 2,
        },
        "TS": {
            "02 CLASICOS/AUTORES": 3,
            "02 CLASICOS/COMPAÑIAS": 4,
            "02 CLASICOS/SELECCION CLASICOS": 2,
            "03 HOMEBREW/AUTORES": 3,
            "03 HOMEBREW/CONCURSOS HOMEBREW": 3,
            "03 HOMEBREW/SELECCION HOMEBREW": 2,
            "04 SELECCIONES": 3,
            "04 SELECCIONES/_COLECCIONES DISCO": 3,
            "04 SELECCIONES/DEMO GAMES": 2,
            "04 SELECCIONES/_BORIEL BASIC GAMES": 2,
            "04 SELECCIONES/_SUPER SELECTION": 2,
            "04 SELECCIONES/_RGS v1.0 COMPILATION": 2,
            "04 SELECCIONES/_SPECTRUM PACKS": 2,
            "05 CLONES & SAGAS": 3,
            "06 TOPS": 2,
            "07 REVISTAS": 2,
            "08 DEMOSCENE": 2,
        },
    },
    # Categorías que son listas cerradas / criterio puro: se indexan (para
    # sustituciones y espejo) pero NO se aprenden reglas de ellas.
    "no_learn_prefixes": [
        "02 CLASICOS/SELECCION CLASICOS",
        "03 HOMEBREW/SELECCION HOMEBREW",
        "04 COLECCIONES DISCO",
        "05 SELECCIONES/BOOKS & MAGAZINES",
        "05 SELECCIONES/_SUPER SELECTION",
        "05 SELECCIONES/_RGS v1.0 COMPILATION",
        "05 SELECCIONES/_SPECTRUM PACKS",
        "07 REVISTAS",
        "08 TOPS",
        "09 MISC",
        "10 APPS ZX",
        "11 DEMOSCENE",
        "12 MAPAS",
    ],
    # Carpetas donde se buscan versiones antiguas para sustituir. Por defecto,
    # todas las especiales (en 00-03 estándar TOSEC conserva versiones antiguas).
    "replace_in_standard": False,
    # Categorías cuyo nombre suele aparecer en el título (SAGAS/DIZZY -> "... Dizzy ...")
    "title_name_prefixes": ["06 CLONES & SAGAS"],
    # Conjunto completo de la colección (una copia de cada archivo) para medir
    # cuántos juegos de un editor hay en total.
    "population_prefix": "00 TOSEC ALL/ALFABETO TOSEC",
    # FE -> TS (prefijos equivalentes)
    "fe_to_ts": {
        "02 CLASICOS/AUTORES": "02 CLASICOS/AUTORES",
        "02 CLASICOS/COMPAÑIAS": "02 CLASICOS/COMPAÑIAS",
        "02 CLASICOS/SELECCION CLASICOS": "02 CLASICOS/SELECCION CLASICOS",
        "03 HOMEBREW/AUTORES": "03 HOMEBREW/AUTORES",
        "03 HOMEBREW/CONCURSOS HOMEBREW": "03 HOMEBREW/CONCURSOS HOMEBREW",
        "03 HOMEBREW/SELECCION HOMEBREW": "03 HOMEBREW/SELECCION HOMEBREW",
        "04 COLECCIONES DISCO": "04 SELECCIONES/_COLECCIONES DISCO",
        "05 SELECCIONES": "04 SELECCIONES",
        "06 CLONES & SAGAS": "05 CLONES & SAGAS",
        "07 REVISTAS": "07 REVISTAS",
        "08 TOPS": "06 TOPS",
        "11 DEMOSCENE": "08 DEMOSCENE",
    },
    # Recorrer también ALFABETO TOSEC (solo lo usan las reglas automáticas, que
    # la Copia rápida no necesita). Desactivado: el índice se construye antes.
    "use_population": False,
    # Umbrales de las reglas aprendidas (ajustados con tu colección v41.10)
    "rule_min_support": 3,       # mín. juegos distintos con ese rasgo en la carpeta
    "rule_min_conf": 0.6,        # mín. proporción de sus juegos que están en la carpeta
    "rule_checked_conf": 0.8,    # a partir de aquí la casilla sale marcada
    "ts_folder_limit": 230,      # aviso de carpeta llena en TS
}

# ---------------------------------------------------------------------------
# Utilidades de texto
# ---------------------------------------------------------------------------

_ARTICLES = r"(the|el|la|los|las|les|le|l'|der|die|das|il|lo|gli|de|het|een|a|an)"


def strip_accents(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def nz(s: str) -> str:
    """Normaliza para comparar: minúsculas, sin acentos, solo letras y números."""
    return re.sub(r"[^a-z0-9]", "", strip_accents(s or "").lower())


def name_variants(s: str) -> set:
    """Variantes de un nombre de persona/empresa para casar editor <-> carpeta.

    "Mojon Twins, The" -> {mojontwinsthe, mojontwins, themojontwins}
    "Daly, Andrew Mark" -> {dalyandrewmark, andrewmarkdaly}
    "PAVEL PLIVA (PAVERO)" -> {pavelplivapavero, pavelpliva, pavero}
    """
    s = (s or "").strip()
    out = set()
    if not s:
        return out
    out.add(nz(s))
    # Alias entre paréntesis
    m = re.match(r"^(.*?)\s*\(([^)]*)\)\s*$", s)
    if m:
        out |= name_variants(m.group(1))
        out |= name_variants(m.group(2))
    # Varios nombres en una carpeta: "GREG FOLLIS & ROY CARTER", "LA MODERNA SOFT - JBGV"
    parts = [x for x in re.split(r"\s+(?:&|and|y|-|/)\s+", s, flags=re.I) if x.strip()]
    if len(parts) > 1:
        for x in parts:
            out |= name_variants(x)
    # "Apellido, Nombre" / "Nombre, The"
    if "," in s:
        a, b = [x.strip() for x in s.split(",", 1)]
        out.add(nz(b + " " + a))
        if re.fullmatch(_ARTICLES, b, re.I):
            out.add(nz(a))
    out.discard("")
    return out


def sort_key(title: str) -> str:
    t = strip_accents(title or "").upper()
    return re.sub(r"[^A-Z0-9 ]", "", t).strip()


def initial_of(title: str) -> str:
    for ch in sort_key(title):
        if ch.isalpha():
            return ch
        if ch.isdigit():
            return "123"
    return "123"


# ---------------------------------------------------------------------------
# Parser de nombres TOSEC
# ---------------------------------------------------------------------------

_TOSEC_RE = re.compile(
    r"^(?P<title>.*?)\s*\((?P<date>(?:19|20)[0-9x]{2}(?:-[0-9x]{2}(?:-[0-9x]{2})?)?|(?:19|20)\d{2}-(?:19|20)\d{2})\)"
    r"\((?P<pub>[^)]*)\)(?P<rest>.*)$",
    re.IGNORECASE,
)
_VERSION_RE = re.compile(r"^(?P<base>.*?)\s+(?P<ver>v\.?\s?\d+(?:\.\d+)*[a-z]?|rev\s?\d+(?:\.\d+)*|r\d+)$", re.IGNORECASE)
_GROUP_RE = re.compile(r"(\([^()]*\)|\[[^\[\]]*\])")


def parse_version(v: Optional[str]) -> Optional[Tuple]:
    if not v:
        return None
    m = re.search(r"(\d+(?:\.\d+)*)([a-z]?)$", v.strip(), re.I)
    if not m:
        return None
    nums = tuple(int(x) for x in m.group(1).split("."))
    letter = m.group(2).lower()
    return nums + ((ord(letter) - 96,) if letter else (0,))


def cmp_version(a: Optional[Tuple], b: Optional[Tuple]) -> Optional[int]:
    if a is None or b is None:
        return None
    n = max(len(a), len(b))
    aa = a[:-1] + (0,) * (n - len(a)) + a[-1:]
    bb = b[:-1] + (0,) * (n - len(b)) + b[-1:]
    return (aa > bb) - (aa < bb)


def parse_name(filename: str) -> Dict[str, Any]:
    base, ext = os.path.splitext(filename)
    ext = ext.lower()
    info: Dict[str, Any] = {
        "name": filename, "ext": ext, "tosec": False, "title": base, "title_full": base,
        "version": None, "version_t": None, "date": "", "year": 0, "pubs": [],
        "tags": [], "flags": [], "title_tags": [],
    }
    m = _TOSEC_RE.match(base)
    if not m:
        info["tkey"] = nz(_strip_article(base))
        info["vkey"] = "|".join([info["tkey"], "", "", "", ext])
        return info
    info["tosec"] = True
    title = m.group("title").strip()
    info["title_full"] = title
    # paréntesis dentro del título: "(demo)", "(Boriel)"...
    tt = re.findall(r"\(([^()]*)\)", title)
    info["title_tags"] = [t.strip() for t in tt if t.strip()]
    title_clean = re.sub(r"\s*\([^()]*\)", "", title).strip()
    vm = _VERSION_RE.match(title_clean)
    if vm:
        title_clean = vm.group("base").strip()
        info["version"] = vm.group("ver")
        info["version_t"] = parse_version(vm.group("ver"))
    info["title"] = title_clean
    info["date"] = m.group("date")
    ym = re.match(r"(\d{4})", m.group("date"))
    info["year"] = int(ym.group(1)) if ym else 0
    info["pubs"] = [p.strip() for p in m.group("pub").split(" - ") if p.strip()]
    for g in _GROUP_RE.findall(m.group("rest")):
        if g.startswith("("):
            info["tags"].append(g[1:-1].strip())
        else:
            info["flags"].append(g[1:-1].strip())
    info["tkey"] = nz(_strip_article(title_clean))
    info["vkey"] = "|".join([
        info["tkey"] + "~" + nz(" ".join(info["title_tags"])),
        ",".join(sorted(nz(p) for p in info["pubs"])),
        ",".join(nz(t) for t in info["tags"]),
        ",".join(nz(f) for f in info["flags"]),
        ext,
    ])
    return info


def _strip_article(t: str) -> str:
    return re.sub(r",\s*" + _ARTICLES + r"$", "", (t or "").strip(), flags=re.I)


def features_of(info: Dict[str, Any]) -> set:
    """Rasgos usados por las reglas aprendidas."""
    f = set()
    for p in info.get("pubs", []):
        k = nz(p)
        if k and k not in ("unknown", "anonymous", "pd", "publicdomain"):
            f.add("pub:" + k)
    for t in info.get("tags", []):
        k = nz(t)
        if k:
            f.add("tag:" + k)
    for fl in info.get("flags", []):
        k = nz(re.sub(r"\d+", "", fl))
        if len(k) >= 3:
            f.add("flag:" + k)
    for t in info.get("title_tags", []):
        k = nz(t)
        if k:
            f.add("ttag:" + k)
    return f


_VARIANT_RE = re.compile(r"^(a|b|f|h|o|p|t|cr|tr)(\d+|\s.*)?$", re.IGNORECASE)


def is_variant(info: Dict[str, Any]) -> bool:
    """Versión alternativa/hackeada/traducida/crackeada ([a], [h ...], [t], [tr ...], [cr]...).
    En tu colección solo el 2-5% de estas acaban en carpetas especiales."""
    return any(_VARIANT_RE.match(f.strip()) for f in info.get("flags", []))


def family_key(info: Dict[str, Any]) -> str:
    """Primera parte del título ('Batman - The Movie' -> 'batman')."""
    return nz(_strip_article(re.split(r"\s+-\s+|:\s+", info.get("title", ""), 1)[0]))


def title_words(title: str) -> str:
    return " " + re.sub(r"[^a-z0-9]+", " ", strip_accents(title or "").lower()).strip() + " "


def feature_label(feat: str) -> str:
    kind, _, val = feat.partition(":")
    return {"pub": "editor", "tag": "etiqueta", "flag": "marca", "ttag": "etiqueta en título"}.get(kind, kind) + f" '{val}'"


# ---------------------------------------------------------------------------
# Estructura de carpetas
# ---------------------------------------------------------------------------

_STRUCT_RE = re.compile(
    r"^(?:[A-Z]|123|#|\d{4}|(?:19|20)xx|\d{4}-\d{4}|_?(?:TAPs?|TZXs?|Z80s?|SNAs?|DISCOS|DSKs?|TRDs?|SCLs?|MGTs?|OTROS)|"
    r"\[[A-Z0-9]+\]|\[?[A-Z0-9#]{1,4}\s?-\s?[A-Z0-9#]{1,4}\]?)$",
    re.IGNORECASE,
)


def is_struct_segment(seg: str) -> bool:
    s = seg.strip()
    if not _STRUCT_RE.match(s):
        return False
    m = re.fullmatch(r"\[?([A-Z0-9#]{1,4})\s?-\s?([A-Z0-9#]{1,4})\]?", s, re.IGNORECASE)
    if m and not re.fullmatch(r"\d{4}-\d{4}", s):
        # Un rango alfabético tiene letras o "123" a cada lado; "MK1 - 2013" no lo es
        for side in (m.group(1), m.group(2)):
            if re.fullmatch(r"\d{4}", side) or (re.search(r"[A-Z]", side, re.I) and re.search(r"\d", side)):
                return False
    return True


def semantic_of(rel_dir: str) -> str:
    """Quita de la ruta las subcarpetas de organización (letras, años, TAPs, rangos)."""
    return "/".join(sg for sg in rel_dir.replace("\\", "/").strip("/").split("/") if sg and not is_struct_segment(sg))


def _natural(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s or "")]


def _norm_path(p: str) -> str:
    return "/".join(nz(x) for x in p.split("/") if x)


def parse_range(seg: str) -> Optional[Tuple[str, str]]:
    s = seg.strip().strip("[]").strip()
    m = re.match(r"^([A-Z0-9#][A-Z0-9# ]{0,15}?)\s*-\s*([A-Z0-9#][A-Z0-9# ]{0,15})$", s, re.I)
    if not m:
        return None
    a, b = m.group(1).strip().upper(), m.group(2).strip().upper()
    if len(a.split()) > 2 or len(b.split()) > 2:
        return None
    if re.fullmatch(r"\d{4}", a) and re.fullmatch(r"\d{4}", b):
        return None  # rango de años, no alfabético
    return a.replace("#", ""), b.replace("#", "")


def title_in_range(skey: str, rng: Tuple[str, str]) -> bool:
    a, b = rng
    t = skey.replace(" ", "")
    a2, b2 = a.replace(" ", ""), b.replace(" ", "")
    if a2.isdigit() or a2 == "123":
        a2 = "0"
    lo = t[: max(1, len(a2))] >= a2[: max(1, len(a2))] or (a2 == "0" and t[:1].isdigit())
    hi = t[: max(1, len(b2))] <= b2
    return bool(lo and hi)


# ---------------------------------------------------------------------------
# Índice
# ---------------------------------------------------------------------------

class SmartIndex:
    """Índice de las carpetas especiales de FE y TS + población (ALFABETO TOSEC)."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.cfg = json.loads(json.dumps(DEFAULT_CONFIG))
        if config:
            for k, v in config.items():
                self.cfg[k] = v
        self.entries: Dict[str, List[Dict[str, Any]]] = {"FE": [], "TS": []}
        self.population: List[Dict[str, Any]] = []
        self.dirs: Dict[str, List[str]] = {"FE": [], "TS": []}
        self.built_at: float = 0
        self.ignore: Dict[str, List[str]] = {"sync_names": [], "sync_categories": []}
        self._derived = False

    # ----- categorías -----
    def category_of(self, coll: str, rel_dir: str) -> Optional[str]:
        rel = rel_dir.replace("\\", "/").strip("/")
        best, depth = None, 0
        for pref, d in self.cfg["special_prefixes"].get(coll, {}).items():
            if (rel == pref or rel.startswith(pref + "/")) and len(pref) > len(best or ""):
                best, depth = pref, d
        if best is None:
            return None
        parts = rel.split("/")
        cat = parts[: min(depth, len(parts))]
        nbase = len(best.split("/"))
        while len(cat) > nbase and is_struct_segment(cat[-1]):
            cat = cat[:-1]
        return "/".join(cat)

    def learnable(self, cat: str) -> bool:
        return not any(cat == p or cat.startswith(p + "/") for p in self.cfg["no_learn_prefixes"])

    def map_fe_to_ts(self, cat: str) -> Optional[str]:
        best = None
        for a in self.cfg["fe_to_ts"]:
            if (cat == a or cat.startswith(a + "/")) and len(a) > len(best or ""):
                best = a
        if best is None:
            return None
        return self.cfg["fe_to_ts"][best] + cat[len(best):]

    # ----- construcción -----
    def build(self, lister: Callable[[str], Iterable[Tuple[str, str, str]]]) -> None:
        """lister(coll) -> iterable de (zona, rel_dir, filename); zona 'special'|'population'."""
        self.entries = {"FE": [], "TS": []}
        self.dirs = {"FE": [], "TS": []}
        self.population = []
        for coll in ("FE", "TS"):
            for zone, rel_dir, name in lister(coll):
                if zone == "dir":
                    rel_dir = rel_dir.replace("\\", "/").strip("/")
                    if self.category_of(coll, rel_dir):
                        self.dirs[coll].append(rel_dir)
                    continue
                if os.path.splitext(name)[1].lower() not in SPECTRUM_EXT:
                    continue
                rel_dir = rel_dir.replace("\\", "/").strip("/")
                if zone == "population":
                    if coll == "FE":
                        self.population.append({"name": name})
                    continue
                cat = self.category_of(coll, rel_dir)
                if not cat:
                    continue
                self.entries[coll].append({"cat": cat, "dir": rel_dir, "name": name})
        self.built_at = time.time()
        self._derive()

    def _derive(self) -> None:
        """Estructuras derivadas (no se guardan en disco)."""
        self._info_cache: Dict[str, Dict[str, Any]] = {}
        self.by_cat: Dict[str, Dict[str, List[Dict[str, Any]]]] = {"FE": defaultdict(list), "TS": defaultdict(list)}
        self.by_vkey: Dict[str, Dict[str, List[Dict[str, Any]]]] = {"FE": defaultdict(list), "TS": defaultdict(list)}
        self.by_tkey_cat: Dict[str, Dict[Tuple[str, str], List[Dict[str, Any]]]] = {"FE": defaultdict(list), "TS": defaultdict(list)}
        self.dir_count: Dict[str, Counter] = {"FE": Counter(), "TS": Counter()}
        self.by_fam_cat: Dict[str, Dict[Tuple[str, str], List[Dict[str, Any]]]] = {"FE": defaultdict(list), "TS": defaultdict(list)}
        for coll in ("FE", "TS"):
            for e in self.entries[coll]:
                info = self.info(e["name"])
                self.by_fam_cat[coll][(family_key(info), e["cat"])].append(e)
                self.by_cat[coll][e["cat"]].append(e)
                self.by_vkey[coll][info["vkey"]].append(e)
                self.by_tkey_cat[coll][(info["tkey"], e["cat"])].append(e)
                self.dir_count[coll][e["dir"]] += 1
        # Reglas: soporte (juegos distintos por rasgo en cada categoría) y población.
        # Población = ALFABETO TOSEC + lo que haya en especiales de FE (sin repetir),
        # contando solo versiones "limpias" (sin [a], [h], [t]...: casi nunca van a especiales).
        self.pop_feat: Counter = Counter()
        seen = set()
        names_all = {p["name"] for p in self.population} | {e["name"] for e in self.entries["FE"]}
        for n in names_all:
            info = self.info(n)
            if is_variant(info):
                continue
            for f in features_of(info):
                if (f, info["tkey"]) not in seen:
                    seen.add((f, info["tkey"]))
                    self.pop_feat[f] += 1
        self.support: Dict[str, Counter] = defaultdict(Counter)   # feat -> Counter(cat)
        self.cat_titles: Dict[str, set] = defaultdict(set)
        for cat, es in self.by_cat["FE"].items():
            if not self.learnable(cat):
                continue
            titles_by_feat: Dict[str, set] = defaultdict(set)
            for e in es:
                info = self.info(e["name"])
                self.cat_titles[cat].add(info["tkey"])
                if is_variant(info):
                    continue
                for f in features_of(info):
                    titles_by_feat[f].add(info["tkey"])
            for f, ts in titles_by_feat.items():
                self.support[f][cat] = len(ts)
        # Nombres de carpeta de autor/compañía/saga -> categoría
        self.name_to_cat: Dict[str, set] = defaultdict(set)
        for cat in self.by_cat["FE"]:
            if not self.learnable(cat):
                continue
            last = cat.split("/")[-1]
            for v in name_variants(last):
                if len(v) >= 3:
                    self.name_to_cat[v].add(cat)
        # Nombre de saga/clon dentro del título
        self.title_names: Dict[str, List[str]] = {}
        for cat in self.by_cat["FE"]:
            if not self.learnable(cat):
                continue
            if not any(cat.startswith(p + "/") for p in self.cfg.get("title_name_prefixes", [])):
                continue
            last = cat.split("/")[-1]
            names = [title_words(x).strip() for x in re.split(r"[-&/]| y | and ", last) if len(nz(x)) >= 3]
            names = [n for n in names if n]
            if names:
                self.title_names[cat] = names
        self.tname_support: Counter = Counter()
        self.tname_pop: Counter = Counter()
        pop_titles = {}
        for n in names_all:
            info = self.info(n)
            if not is_variant(info):
                pop_titles[info["tkey"]] = title_words(info["title"])
        for cat, ns in self.title_names.items():
            pats = [" " + n + " " for n in ns]
            self.tname_pop[cat] = sum(1 for tw in pop_titles.values() if any(pt in tw for pt in pats))
            self.tname_support[cat] = sum(1 for tk in self.cat_titles[cat]
                                          if tk in pop_titles and any(pt in pop_titles[tk] for pt in pats))
        self._derive_quick()
        self._derived = True

    def info(self, name: str) -> Dict[str, Any]:
        c = self._info_cache.get(name)
        if c is None:
            c = parse_name(name)
            self._info_cache[name] = c
        return c

    # ----- persistencia -----
    def save(self, path: str) -> None:
        data = {"built_at": self.built_at, "entries": self.entries, "population": self.population,
                "dirs": self.dirs}
        tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
        try:
            with gzip.open(tmp, "wt", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def load(self, path: str) -> bool:
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f:
                data = json.load(f)
            self.entries = data["entries"]
            self.population = data["population"]
            self.dirs = data.get("dirs") or {"FE": [], "TS": []}
            self.built_at = data.get("built_at", 0)
            self._derive()
            return True
        except Exception:
            return False

    def add_entry(self, coll: str, rel_dir: str, name: str) -> None:
        rel_dir = rel_dir.replace("\\", "/").strip("/")
        cat = self.category_of(coll, rel_dir)
        if not cat:
            return
        e = {"cat": cat, "dir": rel_dir, "name": name}
        self.entries[coll].append(e)
        info = self.info(name)
        self.by_cat[coll][cat].append(e)
        self.by_vkey[coll][info["vkey"]].append(e)
        self.by_tkey_cat[coll][(info["tkey"], cat)].append(e)
        self.by_fam_cat[coll][(family_key(info), cat)].append(e)
        self.dir_count[coll][rel_dir] += 1
        sm = semantic_of(rel_dir)
        self.by_sem[coll][sm].append(e)
        self.sem_all_dirs[coll][sm].add(rel_dir)
        if sm not in self.sem_dirs[coll]:
            self.sem_dirs[coll][sm] = rel_dir
            self._folders_cache = None

    def remove_entry(self, coll: str, rel_dir: str, name: str) -> None:
        rel_dir = rel_dir.replace("\\", "/").strip("/")
        hit = [e for e in self.entries[coll] if e["dir"] == rel_dir and e["name"] == name]
        if not hit:
            return
        e = hit[0]
        info = self.info(name)
        for lst in (self.entries[coll], self.by_cat[coll][e["cat"]], self.by_vkey[coll][info["vkey"]],
                    self.by_tkey_cat[coll][(info["tkey"], e["cat"])],
                    self.by_fam_cat[coll][(family_key(info), e["cat"])],
                    self.by_sem[coll][semantic_of(e["dir"])]):
            try:
                lst.remove(e)
            except ValueError:
                pass
        self.dir_count[coll][rel_dir] -= 1

    # ----- estadísticas -----
    def stats(self) -> Dict[str, Any]:
        return {
            "built_at": self.built_at,
            "fe_special_files": len(self.entries["FE"]),
            "ts_special_files": len(self.entries["TS"]),
            "fe_categories": len(self.by_cat["FE"]) if self._derived else 0,
            "ts_categories": len(self.by_cat["TS"]) if self._derived else 0,
            "population": len(self.population),
        }

    # -----------------------------------------------------------------------
    # Colocación dentro de una categoría (letras, años, TAPs, rangos...)
    # -----------------------------------------------------------------------
    def place(self, coll: str, cat: str, info: Dict[str, Any], exclude_tkey: Optional[str] = None) -> Tuple[str, List[str]]:
        """Devuelve (rel_dir, avisos) para colocar el archivo dentro de la categoría,
        imitando cómo están colocados sus vecinos."""
        cands = [e for e in self.by_cat[coll].get(cat, [])
                 if not exclude_tkey or self.info(e["name"])["tkey"] != exclude_tkey]
        if not cands:
            return cat, ["carpeta vacía: se copia en la raíz de la categoría"]
        return self._place(coll, cat, cands, info)

    def _place(self, coll: str, cat: str, cands: List[Dict[str, Any]], info: Dict[str, Any]) -> Tuple[str, List[str]]:
        """cat = prefijo común de los candidatos ('' = usar la ruta completa)."""
        warns: List[str] = []
        skey = sort_key(info["title"])
        ncat = len(cat.split("/")) if cat else 0

        def J(ss):
            return "/".join(([cat] if cat else []) + list(ss))

        def segs(e):
            return e["dir"].split("/")[ncat:]

        # 1) Organización por años
        def ykey(i):
            return str(i.get("year")) if i.get("year") else (i.get("date") or "")[:4].lower()

        year = info.get("year") or 0
        my_y = ykey(info)
        year_pos = None
        for e in cands[:400]:
            ss = segs(e)
            iy = ykey(self.info(e["name"]))
            if iy and iy in ss:
                year_pos = ss.index(iy)
                break
        if year_pos is not None:
            same_year = [e for e in cands if len(segs(e)) > year_pos and segs(e)[year_pos].lower() == my_y.lower()]
            if same_year:
                cands = same_year
            elif my_y:
                # No existe aún la carpeta del año: copiar la estructura del año más cercano
                def yd(e):
                    try:
                        return abs(int(segs(e)[year_pos]) - year) if year else 0
                    except Exception:
                        return 9999
                near = min(cands, key=yd)
                ss = segs(near)[: year_pos + 1]
                ss[year_pos] = str(year) if year else my_y
                for i, sg in enumerate(ss[:year_pos]):
                    m = re.fullmatch(r"(\d{4})-(\d{4})", sg)
                    if year and m and not (int(m.group(1)) <= year <= int(m.group(2))):
                        warns.append(f"revisa la carpeta de década '{sg}' para {year}")
                warns.append(f"se crea la carpeta del año {ss[year_pos]}")
                return J(ss), warns

        # 2) Mismo formato
        same_ext = [e for e in cands if e["name"].lower().endswith(info["ext"])]
        if same_ext:
            cands = same_ext
        else:
            tgroup = TS_TYPE.get(info["ext"])
            grp = [e for e in cands if TS_TYPE.get(os.path.splitext(e["name"])[1].lower()) == tgroup]
            if grp:
                cands = grp

        # 3) Encaje por letra / rango alfabético
        letter = initial_of(info["title"])

        def fit(e) -> int:
            score = 0
            for s in segs(e):
                su = s.strip().upper()
                if re.fullmatch(r"[A-Z]|123|#", su):
                    score += 2 if (su == letter or (su in ("123", "#") and letter == "123")) else -5
                else:
                    rng = parse_range(s)
                    if rng:
                        score += 2 if title_in_range(skey, rng) else -1
            return score

        dirs: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for e in cands:
            dirs[e["dir"]].append(e)
        scored = {d: fit(es[0]) for d, es in dirs.items()}
        best = max(scored.values())
        if best < 0:
            # Ninguna carpeta de letra encaja: crear la de su letra a imagen de otra
            any_e = cands[0]
            ss = segs(any_e)
            for i, s in enumerate(ss):
                if re.fullmatch(r"[A-Z]|123|#", s.strip().upper()):
                    ss[i] = letter
                    warns.append(f"se crea la carpeta de letra '{letter}'")
                    return J(ss[: i + 1]), warns
        pool = [e for d, es in dirs.items() if scored[d] == best for e in es]

        # 4) Vecino alfabético (el anterior; si es el primero, el siguiente)
        pool.sort(key=lambda e: sort_key(self.info(e["name"])["title"]))
        prev = None
        for e in pool:
            if sort_key(self.info(e["name"])["title"]) <= skey:
                prev = e
            else:
                if prev is None:
                    prev = e
                break
        target = (prev or pool[-1])["dir"]
        if coll == "TS" and self.dir_count[coll][target] >= self.cfg["ts_folder_limit"]:
            warns.append(f"la carpeta TS ya tiene {self.dir_count[coll][target]} archivos (límite ~256)")
        return target, warns

    # -----------------------------------------------------------------------
    # Reglas aprendidas
    # -----------------------------------------------------------------------
    def rule_candidates(self, info: Dict[str, Any], loo: bool = False) -> Dict[str, Dict[str, Any]]:
        """Categorías FE sugeridas por reglas. loo=True descuenta el propio archivo
        (para evaluar con la colección existente)."""
        out: Dict[str, Dict[str, Any]] = {}
        feats = features_of(info)
        tkey = info["tkey"]
        min_sup = self.cfg["rule_min_support"]
        min_conf = self.cfg["rule_min_conf"]
        for f in feats:
            pop = self.pop_feat.get(f, 0)
            for cat, sup in self.support.get(f, {}).items():
                in_cat = tkey in self.cat_titles.get(cat, ())
                s, p = sup, pop
                if loo:
                    if in_cat:
                        s -= 1
                    p -= 1
                p = max(p, s, 1)
                if s < min_sup:
                    continue
                conf = s / p
                if conf < min_conf:
                    continue
                label = feature_label(f)
                if f.startswith("pub:"):
                    orig = next((x for x in info.get("pubs", []) if "pub:" + nz(x) == f), None)
                    if orig:
                        label = f"editor '{orig}'"
                reason = f"{label}: {s} de sus {p} juegos están aquí"
                if cat not in out or conf > out[cat]["conf"]:
                    out[cat] = {"conf": round(conf, 3), "reason": reason, "rule": f}
        # Nombre de la saga/clon en el título
        tw = title_words(info.get("title", ""))
        for cat, ns in self.title_names.items():
            if not any(" " + n + " " in tw for n in ns):
                continue
            s_, p_ = self.tname_support[cat], self.tname_pop[cat]
            if loo:
                if tkey in self.cat_titles.get(cat, ()):
                    s_ -= 1
                p_ -= 1
            p_ = max(p_, s_)
            if s_ < 1 or p_ <= 0:
                continue
            conf = s_ / p_
            if conf < min_conf:
                continue
            reason = f"el título contiene '{cat.split('/')[-1]}' ({s_} de {p_} juegos así están aquí)"
            if cat not in out or out[cat]["conf"] < conf:
                out[cat] = {"conf": round(conf, 3), "reason": reason, "rule": "title:" + cat}
        # Nombre de la carpeta = editor (AUTORES/COMPAÑIAS...): basta 1 juego de soporte
        year = info.get("year", 0) or 0
        for pname in info.get("pubs", []):
            f = "pub:" + nz(pname)
            for v in name_variants(pname):
                for cat in self.name_to_cat.get(v, ()):
                    top = cat.split("/")[0]
                    if top == "02 CLASICOS" and year >= 1994:
                        continue
                    if top == "03 HOMEBREW" and 0 < year < 1994:
                        continue
                    s = self.support.get(f, {}).get(cat, 0)
                    p = self.pop_feat.get(f, 0)
                    if loo:
                        if tkey in self.cat_titles.get(cat, ()):
                            s -= 1
                        p -= 1
                    p = max(p, s)
                    conf = (s / p) if p > 0 else 1.0
                    conf = max(conf, 0.5)
                    reason = (f"la carpeta se llama como el editor '{pname}' ({s} de sus {p} juegos están aquí)"
                              if p > 0 else f"la carpeta se llama como el editor '{pname}'")
                    if cat not in out or out[cat]["conf"] < conf:
                        out[cat] = {"conf": round(conf, 3), "reason": reason, "rule": "name:" + v}
        return out

    # -----------------------------------------------------------------------
    # Análisis de un archivo nuevo
    # -----------------------------------------------------------------------
    def analyze(self, filename: str, collections: Tuple[str, ...] = ("FE", "TS")) -> Dict[str, Any]:
        info = parse_name(filename)
        res: Dict[str, Any] = {
            "filename": filename,
            "info": {k: info[k] for k in ("title", "version", "year", "pubs", "tags", "flags", "tosec")},
            "replacements": [], "additions": [], "notes": [],
        }
        replaced_cats: Dict[str, set] = {"FE": set(), "TS": set()}

        # 1) Sustituciones (misma clave sin versión, distinta versión)
        for coll in collections:
            for e in self.by_vkey[coll].get(info["vkey"], []):
                if e["name"] == filename:
                    replaced_cats[coll].add(e["cat"])
                    res["notes"].append(f"{coll}: ya está en {e['dir']}")
                    continue
                old = self.info(e["name"])
                c = cmp_version(info["version_t"], old["version_t"])
                if c is not None and c <= 0:
                    res["notes"].append(f"{coll}: en {e['dir']} hay una versión igual o más nueva ({e['name']})")
                    replaced_cats[coll].add(e["cat"])
                    continue
                comparable = c is not None
                if not comparable and not (info["version_t"] and not old["version_t"]):
                    # Sin versiones que comparar (p.ej. cambia solo la fecha): proponer desmarcado
                    pass
                res["replacements"].append({
                    "collection": coll, "dir": e["dir"], "category": e["cat"],
                    "old_name": e["name"], "old_version": old["version"], "new_version": info["version"],
                    "checked": comparable,
                    "reason": ("versión más nueva" if comparable else "misma ficha, versión no comparable: revisa"),
                })
                replaced_cats[coll].add(e["cat"])

        # 2) Añadidos por reglas (en FE) y su equivalente en TS
        if is_variant(info):
            res["notes"].append("variante [a]/[h]/[t]/[tr]/[cr]: no se proponen carpetas especiales nuevas "
                                "(en tu colección solo el 2-5% de estas van a especiales)")
            return res
        fam = family_key(info)
        for cat, r in sorted(self.rule_candidates(info).items(), key=lambda kv: -kv[1]["conf"]):
            targets = []
            if "FE" in collections:
                targets.append(("FE", cat))
            if "TS" in collections:
                tcat = self.map_fe_to_ts(cat)
                if tcat and tcat in self.by_cat["TS"]:
                    targets.append(("TS", tcat))
            for coll, c in targets:
                if c in replaced_cats[coll]:
                    continue
                if self.by_tkey_cat[coll].get((info["tkey"], c)):
                    others = [e["name"] for e in self.by_tkey_cat[coll][(info["tkey"], c)]][:2]
                    res["notes"].append(f"{coll}: {c} ya tiene este juego ({'; '.join(others)})")
                    continue
                d, warns = self.place(coll, c, info)
                checked = r["conf"] >= self.cfg["rule_checked_conf"]
                similar = [e["name"] for e in self.by_fam_cat[coll].get((fam, c), [])] if len(fam) >= 4 else []
                if similar:
                    checked = False
                    warns = warns + [f"hay un juego parecido aquí: {similar[0]}"]
                res["additions"].append({
                    "collection": coll, "category": c, "dir": d, "reason": r["reason"],
                    "conf": r["conf"], "checked": checked, "warnings": warns,
                })
        return res


    # =======================================================================
    # COPIA RÁPIDA: carpetas "con significado" (sin letras, años, TAPs, rangos)
    # =======================================================================
    def _derive_quick(self) -> None:
        self.by_sem: Dict[str, Dict[str, List[Dict[str, Any]]]] = {"FE": defaultdict(list), "TS": defaultdict(list)}
        self.sem_dirs: Dict[str, Dict[str, str]] = {"FE": {}, "TS": {}}
        self.sem_all_dirs: Dict[str, Dict[str, set]] = {"FE": defaultdict(set), "TS": defaultdict(set)}
        for coll in ("FE", "TS"):
            for d in sorted(set(self.dirs.get(coll, [])) | {e["dir"] for e in self.entries[coll]}, key=len):
                sm = semantic_of(d)
                if not sm:
                    continue
                self.sem_all_dirs[coll][sm].add(d)
                if sm not in self.sem_dirs[coll]:
                    self.sem_dirs[coll][sm] = d          # la ruta real más corta
            for e in self.entries[coll]:
                self.by_sem[coll][semantic_of(e["dir"])].append(e)
        self._ts_norm = {}
        self._ts_children: Dict[str, List[str]] = defaultdict(list)
        for sm in self.sem_dirs["TS"]:
            self._ts_norm.setdefault(_norm_path(sm), sm)
            parent = sm.rsplit("/", 1)[0] if "/" in sm else ""
            self._ts_children[_norm_path(parent)].append(sm)
        self._folders_cache = None

    def ts_equivalent(self, sem_fe: str) -> Tuple[Optional[str], str]:
        """Carpeta de TS equivalente a una de FE. Devuelve (sem_ts, tipo):
        'igual' | 'parecida' (nombres casi iguales) | 'ninguna'."""
        m = self.map_fe_to_ts(sem_fe)
        if not m:
            return None, "ninguna"
        if m in self.sem_dirs["TS"]:
            return m, "igual"
        hit = self._ts_norm.get(_norm_path(m))
        if hit:
            return hit, "igual"
        # Carpeta nueva dentro de una carpeta de TS repartida en rangos (p. ej. un autor nuevo)
        if "/" in m:
            parent, last = m.rsplit("/", 1)
            p_ts = parent if parent in self.sem_dirs["TS"] else self._ts_norm.get(_norm_path(parent))
            if p_ts and self._range_children("TS", p_ts):
                return f"{p_ts}/{last}", "nueva"
        # Subir por la ruta: casar la parte común y buscar el hijo más parecido
        parts = m.split("/")
        base_parts: List[str] = []
        for i, seg in enumerate(parts):
            cur = "/".join(base_parts + [seg])
            exact = self._ts_norm.get(_norm_path(cur))
            if exact:
                base_parts = exact.split("/")
                continue
            kids = self._ts_children.get(_norm_path("/".join(base_parts)), [])
            best, ratio = None, 0.0
            for k in kids:
                r = difflib.SequenceMatcher(None, nz(k.rsplit("/", 1)[-1]), nz(seg)).ratio()
                if r > ratio:
                    best, ratio = k, r
            if best and ratio >= 0.8:
                base_parts = best.split("/")
                continue
            # En TS puede haber un nivel extra (MIAS/_MISC/MARCO & TITO...): buscar más abajo
            pre = "/".join(base_parts) + "/"
            deeper = [k for k in self.sem_dirs["TS"]
                      if k.startswith(pre) and nz(k.rsplit("/", 1)[-1]) == nz(seg)]
            if deeper:
                base_parts = min(deeper, key=len).split("/")
                continue
            # Último nivel (p. ej. un autor nuevo) en una carpeta de TS repartida en rangos
            # (AUTORES/123-F, G-O...): se creará dentro del rango que le toque.
            if i == len(parts) - 1 and self._range_children("TS", "/".join(base_parts)):
                return "/".join(base_parts + [seg]), "nueva"
            return None, "ninguna"
        return "/".join(base_parts), "parecida"

    def folders(self) -> Dict[str, Any]:
        """Lista para el buscador del navegador."""
        if getattr(self, "_folders_cache", None):
            return self._folders_cache
        out: Dict[str, Any] = {"FE": [], "TS": []}
        for coll in ("FE", "TS"):
            cnt = Counter()
            for sm, es in self.by_sem[coll].items():
                cnt[sm] = len(es)
            # sumar los archivos de subcarpetas con significado
            total = Counter()
            for sm, n in cnt.items():
                parts = sm.split("/")
                for i in range(1, len(parts) + 1):
                    total["/".join(parts[:i])] += n
            for sm in sorted(self.sem_dirs[coll], key=lambda x: x.lower()):
                item = {"p": sm, "n": total.get(sm, 0),
                        "s": sum(1 for d in self.sem_all_dirs[coll].get(sm, ()) if d != sm)}
                if coll == "FE":
                    ts, kind = self.ts_equivalent(sm)
                    item["ts"] = ts
                    item["k"] = kind
                out[coll].append(item)
        self._folders_cache = out
        return out

    def subdirs(self, coll: str, sem: str) -> List[Dict[str, Any]]:
        """Rutas reales dentro de una carpeta (letras, años, TAPs, rangos...)."""
        out = []
        for d in self.sem_all_dirs[coll].get(sem, ()):
            n = self.dir_count[coll].get(d, 0)
            rel = d[len(sem) + 1:] if d.startswith(sem + "/") else ("(raíz)" if d == sem else d)
            out.append({"d": d, "rel": rel, "n": n})
        out.sort(key=lambda x: _natural(x["rel"]))
        return out

    def ts_dir_for_fe_dir(self, fe_sem: str, fe_dir: str, ts_sem: str) -> Optional[str]:
        """Si eliges FE .../_SUPER SELECTION/B, buscar TS .../_SUPER SELECTION/B."""
        if not fe_dir or not ts_sem or not fe_dir.startswith(fe_sem):
            return None
        want = _norm_path(ts_sem + fe_dir[len(fe_sem):])
        for d in self.sem_all_dirs["TS"].get(ts_sem, ()):
            if _norm_path(d) == want:
                return d
        return None

    def add_dir(self, coll: str, rel_dir: str) -> None:
        rel_dir = rel_dir.replace("\\", "/").strip("/")
        if not self.category_of(coll, rel_dir):
            return
        sm = semantic_of(rel_dir)
        if rel_dir not in self.sem_all_dirs[coll].get(sm, ()):
            self.dirs[coll].append(rel_dir)
            self.sem_all_dirs[coll][sm].add(rel_dir)
            if sm not in self.sem_dirs[coll]:
                self.sem_dirs[coll][sm] = rel_dir
            self._folders_cache = None

    def _range_children(self, coll: str, parent_sem: str) -> List[str]:
        """Subcarpetas de rango alfabético (123-F, G-O...) de una carpeta."""
        out = []
        for d in self.sem_all_dirs[coll].get(parent_sem, ()):
            last = d.rsplit("/", 1)[-1]
            if d != parent_sem and is_struct_segment(last) and parse_range(last):
                out.append(d)
        return sorted(out, key=lambda x: _natural(x.rsplit("/", 1)[-1]))

    def new_folder_dir(self, coll: str, sem: str) -> Tuple[str, List[str]]:
        """Ruta real para una carpeta que existe o que hay que crear. Si su carpeta madre
        está repartida en rangos (AUTORES/123-F, G-O...), se crea dentro del que le toque."""
        if sem in self.sem_dirs[coll]:
            return self.sem_dirs[coll][sem], []
        if "/" not in sem:
            return sem, ["la carpeta no existe: se creará"]
        parent, name = sem.rsplit("/", 1)
        ranges = self._range_children(coll, parent)
        if ranges:
            key = sort_key(name)
            pick = next((r for r in ranges if title_in_range(key, parse_range(r.rsplit("/", 1)[-1]))), ranges[-1])
            n_sub = sum(1 for d in self.dirs.get(coll, []) if d.rsplit("/", 1)[0] == pick)
            warns = [f"se creará la carpeta '{name}' dentro de {pick.rsplit('/', 1)[-1]}"]
            if coll == "TS" and n_sub >= self.cfg["ts_folder_limit"]:
                warns.append(f"{pick.rsplit('/', 1)[-1]} ya tiene {n_sub} carpetas (límite 255)")
            return f"{pick}/{name}", warns
        base = self.sem_dirs[coll].get(parent, parent)
        return f"{base}/{name}", ["la carpeta no existe: se creará"]

    def plan_folder(self, name: str, coll: str, sem: str, fixed_dir: Optional[str], main_ext: str) -> Dict[str, Any]:
        """Copiar una carpeta entera (con su contenido) dentro de la carpeta 'sem'."""
        info = parse_name(name + (main_ext or ""))
        info["ext"] = main_ext or info.get("ext") or ""
        row: Dict[str, Any] = {"collection": coll, "sem": sem, "status": "add", "kind": "folder",
                               "warnings": [], "old_name": None, "old_version": None, "new_version": None,
                               "replace_checked": False,
                               "choices": [x["d"] for x in self.subdirs(coll, sem)][:400]}
        cands = self.by_sem[coll].get(sem, [])
        if fixed_dir:
            d = fixed_dir.replace("\\", "/").strip("/")
        elif cands:
            d, w = self._place(coll, "", cands, info)
            row["warnings"] += [x for x in w if "carpeta TS" not in x]
        else:
            d, w = self.new_folder_dir(coll, sem)
            row["warnings"] += w
        row["dir"] = d
        target = f"{d}/{name}" if d else name
        existing = [x for x in self.sem_all_dirs[coll].get(semantic_of(target), ()) if x.lower() == target.lower()]
        if existing:
            row["warnings"].append("ya existe una carpeta con ese nombre ahí: se fusiona (los archivos iguales se sobrescriben)")
        return row

    def plan_file(self, filename: str, coll: str, sem: str, fixed_dir: Optional[str] = None) -> Dict[str, Any]:
        """Qué pasará al copiar 'filename' a la carpeta 'sem' de 'coll'.
        fixed_dir: subcarpeta exacta elegida por el usuario (si no, se calcula)."""
        info = parse_name(filename)
        row: Dict[str, Any] = {"collection": coll, "sem": sem, "status": "add", "warnings": [],
                               "old_name": None, "old_version": None, "new_version": info["version"],
                               "replace_checked": False,
                               "choices": [x["d"] for x in self.subdirs(coll, sem)][:400]}
        cands = self.by_sem[coll].get(sem, [])
        # ¿ya está o hay otra versión?
        for e in cands:
            if e["name"].lower() == filename.lower():
                fd = (fixed_dir or "").replace("\\", "/").strip("/")
                if fd and fd != e["dir"]:
                    row.update(dir=fd)
                    row["warnings"].append(f"ya está en {e['dir']}: se copiará además aquí")
                    return row
                row.update(status="overwrite", dir=e["dir"])
                row["warnings"].append("ya está aquí: se sobrescribe con el nuevo")
                return row
        older, newer = [], []
        for e in cands:
            if e["name"] == filename:
                continue
            o = self.info(e["name"])
            if o["vkey"] != info["vkey"]:
                continue
            c = cmp_version(info["version_t"], o["version_t"])
            (newer if c is not None and c <= 0 else older).append((e, o, c))
        if newer:
            e, o, _ = newer[0]
            row["warnings"].append(f"aquí ya hay una versión igual o más nueva: {e['name']}")
        if older:
            e, o, c = older[0]
            row.update(status="replace", dir=e["dir"], old_name=e["name"], old_version=o["version"],
                       replace_checked=c is not None)
            if c is None:
                row["warnings"].append("no hay número de versión que comparar: revisa antes de sustituir")
            return row
        if fixed_dir:
            d = fixed_dir.replace("\\", "/").strip("/")
            if d not in self.sem_all_dirs[coll].get(sem, ()):
                row["warnings"].append("la subcarpeta no existe: se creará")
            if cands:
                auto, _ = self._place(coll, "", cands, info)
                if auto != d:
                    row["warnings"].append(f"por orden alfabético le tocaría {auto}")
        elif cands:
            d, w = self._place(coll, "", cands, info)
            row["warnings"] += w
        else:
            d, w = self.new_folder_dir(coll, sem)
            row["warnings"] += w
        row["dir"] = d
        if coll == "TS" and self.dir_count[coll].get(d, 0) >= self.cfg["ts_folder_limit"]:
            row["warnings"].append(f"la carpeta TS ya tiene {self.dir_count[coll][d]} archivos (límite ~256)")
        return row

    # -----------------------------------------------------------------------
    # Espejo FE -> TS
    # -----------------------------------------------------------------------
    def sync_gaps(self, limit: int = 5000) -> Dict[str, Any]:
        ts_names_by_cat: Dict[str, set] = defaultdict(set)
        for e in self.entries["TS"]:
            ts_names_by_cat[e["cat"]].add(e["name"].lower())
        ign_names = set(n.lower() for n in self.ignore.get("sync_names", []))
        ign_cats = set(self.ignore.get("sync_categories", []))
        gaps, missing_cats = [], Counter()
        for e in self.entries["FE"]:
            if e["cat"] in ign_cats or e["name"].lower() in ign_names:
                continue
            tcat = self.map_fe_to_ts(e["cat"])
            if not tcat:
                continue
            if tcat not in self.by_cat["TS"]:
                missing_cats[e["cat"]] += 1
                continue
            if e["name"].lower() in ts_names_by_cat[tcat]:
                continue
            info = self.info(e["name"])
            d, warns = self.place("TS", tcat, info)
            gaps.append({"fe_dir": e["dir"], "name": e["name"], "fe_category": e["cat"],
                         "ts_category": tcat, "ts_dir": d, "warnings": warns})
            if len(gaps) >= limit:
                break
        return {"gaps": gaps, "total": len(gaps),
                "categories_missing_in_ts": [{"category": c, "files": n} for c, n in missing_cats.most_common()]}


# ---------------------------------------------------------------------------
# Lister real (os.walk) para app.py
# ---------------------------------------------------------------------------

def make_os_lister(bases: Dict[str, str], cfg: Dict[str, Any]) -> Callable[[str], Iterable[Tuple[str, str, str]]]:
    def lister(coll: str):
        base = bases.get(coll)
        if not base or not os.path.isdir(base):
            return
        roots = [("special", p) for p in cfg["special_prefixes"].get(coll, {})]
        if coll == "FE" and cfg.get("use_population"):
            roots.append(("population", cfg["population_prefix"]))
        seen_roots = set()
        # evitar recorrer dos veces prefijos anidados
        for zone, pref in sorted(roots, key=lambda x: len(x[1])):
            if any(pref.startswith(r + "/") for z, r in seen_roots if z == zone):
                continue
            seen_roots.add((zone, pref))
            top = os.path.join(base, *pref.split("/"))
            if not os.path.isdir(top):
                continue
            for root, _dirs, files in os.walk(top):
                rel = os.path.relpath(root, base).replace("\\", "/")
                if zone == "special":
                    yield "dir", rel, ""
                for fn in files:
                    yield zone, rel, fn
    return lister
