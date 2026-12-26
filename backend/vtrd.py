# -*- coding: utf-8 -*-
"""
Novedades de VTRD (https://vtrd.in) para la colección FE:
04 COLECCIONES DISCO\\VTRD\\{GAMES,RUSSIAN,DEMOS,TRANSLATED}\\{123,A..Z}

Cada revisión lee el catálogo entero (unas 30 páginas) y lo compara con el
de la vez anterior:
  - URL que no estaba          -> NUEVO
  - URL conocida con otros sectores o con otro ID de release -> VERSIÓN NUEVA
Lo nuevo se descarga, se descomprime, se nombra en TOSEC (formato acordado
el 11-12-2026) y se deja en TEMP\\VTRD\\<CARPETA>\\<LETRA>\\ para revisarlo.
Desde la pestaña VTRD se pasa a la colección (o se descarta).

La primera vez toma como "ya los tengo" las URLs de _vtrd_tools
(rename_plan.csv, faltan.csv y descargados.txt) y, si no están, todo el catálogo.
"""
from __future__ import annotations

import csv
import difflib
import html
import io
import json
import os
import re
import shutil
import subprocess
import time
import unicodedata
import urllib.parse
import zipfile
from datetime import datetime
from html.parser import HTMLParser
from typing import Any, Callable, Dict, List, Optional, Tuple

BASE_URL = "https://vtrd.in/"
LISTAS = ["123"] + [chr(c) for c in range(ord("a"), ord("z") + 1)] + ["full_ver", "demo_ver", "translat", "remix"]
CARPETA_DE_RUTA = {"gamez": "GAMES", "full_ver": "RUSSIAN", "demo_ver": "DEMOS", "translat": "TRANSLATED"}
CARPETAS = ["GAMES", "RUSSIAN", "DEMOS", "TRANSLATED"]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) ZX-Organizer"

DEFAULT_CFG: Dict[str, Any] = {
    "activo": True,            # revisar también en la tarea programada
    "cada_horas": 24,          # como mucho una revisión del catálogo cada N horas (tarea programada)
    "pausa_ms": 400,           # pausa entre peticiones a vtrd.in
    "max_por_vuelta": 80,      # descargas como mucho por revisión (el resto, en la siguiente)
    "excluir": [],             # etiquetas a no descargar, p. ej. ["[b]", "[old]", "[demo]"]
    "carpetas": CARPETAS,      # qué carpetas de VTRD vigilar
}

# ---------------------------------------------------------------------------
# Nombre TOSEC (código del documento de traspaso, validado con 15.000 archivos)
# ---------------------------------------------------------------------------
TAGS = {'48/128k': '[48-128K]', '128k only': '[128K]', '48k only': '[48K]', 'dsk': '[dsk]', 'txt': '[txt]', 'mod': '[m]',
        'bugfix': '[f]', 'pentfix': '[f pentagon]', '-bad': '[b]', '-oldvers': '[old]', '+3dos': '[+3DOS]',
        'compil': '[compil]', 'kemp8bit': '[kempston 8bit]', 'ula+': '[ULA+]', 'bw/col': '[bw-col]', 'km': '[km]',
        'cvx': '[cvx]', 'slk': '[slk]', '2 in 1': '[2 in 1]', '256k': '[256K]', '1k': '[1K]', '4k': '[4K]',
        '256b': '[256b]', '512b': '[512b]', 'gs': '[GS]', 'sd': '[SD]', 'multicol': '[multicolor]', 'demo': '[demo]',
        '!denied': '[denied]'}
LANG = {'rus': 'ru', 'eng': 'en', 'esp': 'es', 'pol': 'pl', 'ukr': 'uk', 'cz': 'cs', 'cze': 'cs', 'cez': 'cs',
        'spa': 'es', 'ita': 'it', 'ger': 'de', 'fre': 'fr', 'por': 'pt'}
CYR = dict(zip('абвгдеёжзийклмнопрстуфхцчшщъыьэюяіїєґў',
               ['a', 'b', 'v', 'g', 'd', 'e', 'e', 'zh', 'z', 'i', 'y', 'k', 'l', 'm', 'n', 'o', 'p', 'r', 's', 't',
                'u', 'f', 'kh', 'ts', 'ch', 'sh', 'shch', '', 'y', '', 'e', 'yu', 'ya', 'i', 'i', 'ye', 'g', 'u']))


def yy(y) -> int:
    y = int(y)
    return 2000 + y if y <= 30 else 1900 + y


def split_who(s: str):
    s = (s or "").strip()
    if not s or s.lower() == 'author':
        return [], (None, None)
    years = re.findall(r"'(\d\d)\b", s)
    y = yy(years[0]) if years else None
    ylast = max(yy(x) for x in years) if years else None
    s = re.sub(r"'\d\d\b", "", s)
    clean: List[str] = []
    for n in [n.strip() for n in s.split(',') if n.strip()]:
        n = re.sub(r'\s+(Ltd\.?|Limited|Inc\.?|S\.A\.?|S\.L\.?|Co\.?|GmbH|LLC)$', '', n, flags=re.I).strip()
        if n and n not in clean:
            clean.append(n)
    return clean, (y, ylast)


def translit(s: str) -> str:
    o = []
    for ch in s:
        low = ch.lower()
        if low in CYR:
            t = CYR[low]
            o.append(t.capitalize() if ch != low and t else t)
        else:
            o.append(ch)
    return ''.join(o)


def safe(s: str) -> str:
    s = translit(s)
    s = s.replace(': ', ' - ').replace(':', '-').replace('/', '-').replace('\\', '-')
    s = re.sub(r'[*?"<>|]', '', s)
    return re.sub(r'\s+', ' ', s).strip().rstrip('.')


def build_name(cat_name: str, firm: str, version: str, folder: str, ext: str = "") -> str:
    name = (cat_name or "").strip()
    tags: List[str] = []
    langs: List[str] = []
    alts: List[str] = []
    while True:
        m = re.search(r'\s*\(([^()]*)\)\s*$', name)
        if not m:
            break
        t = m.group(1).strip()
        name = name[:m.start()].rstrip()
        tl = t.lower()
        if re.fullmatch(r'[a-z]{2,3}(/[a-z]{2,3})+', tl) and all(x in LANG for x in tl.split('/')):
            langs = [LANG[x] for x in tl.split('/')] + langs
        elif tl in LANG:
            langs = [LANG[tl]] + langs
        elif tl in TAGS:
            tags.insert(0, TAGS[tl])
        elif tl.startswith('!') or tl.startswith('-') or tl == '+3dos':
            tags.insert(0, '[' + safe(t.lstrip('!')) + ']')
        else:
            alts.insert(0, t)
    pubs, (y, _) = split_who(firm)
    rel, (_, ry) = split_who(version)
    if not langs and folder in ('RUSSIAN', 'TRANSLATED'):
        langs = ['ru']
    date = str(y) if y else '19xx' if (ry or 0) < 2000 else '20xx'
    out = f"{safe(name)} ({date})({safe(' - '.join(pubs)) if pubs else '-'})"
    if langs:
        out += '(' + '-'.join(dict.fromkeys(langs)) + ')'
    out += ''.join(tags)
    if rel:
        out += '[TR-DOS ' + safe(' - '.join(rel)) + (f" {ry}" if ry else "") + ']'
    if alts:
        out += '[aka ' + safe('; '.join(alts)) + ']'
    return out + ext


def letter_of(name: str) -> str:
    """Regla definitiva: primer carácter del nombre TOSEC final, sin acentos; si no es A-Z -> 123."""
    if not name:
        return "123"
    c = unicodedata.normalize('NFKD', name)[0].upper()
    return c if 'A' <= c <= 'Z' else '123'


def free_name(dirs: List[str], base: str, ext: str) -> str:
    """Nombre libre en todas las carpetas dadas: base.ext, base[a].ext, base[a2].ext..."""
    cand = base + ext
    i = 1
    while any(os.path.exists(os.path.join(d, cand)) for d in dirs if d):
        cand = f"{base}{'[a]' if i == 1 else f'[a{i}]'}{ext}"
        i += 1
    return cand


# ---------------------------------------------------------------------------
# Lectura del catálogo
# ---------------------------------------------------------------------------
class _RowParser(HTMLParser):
    """Recoge filas <tr> como listas de celdas {texto, enlaces}."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows: List[List[Dict[str, Any]]] = []
        self._row: Optional[List[Dict[str, Any]]] = None
        self._cell: Optional[Dict[str, Any]] = None
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._close_row()
            self._row = []
        elif tag in ("td", "th"):
            if self._row is None:
                self._row = []
            self._close_cell()
            self._cell = {"t": [], "a": [], "th": tag == "th"}
        elif tag == "a" and self._cell is not None:
            href = dict(attrs).get("href")
            if href:
                self._cell["a"].append(href)
        elif tag == "br" and self._cell is not None:
            self._cell["t"].append(" ")

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            self._close_cell()
        elif tag == "tr":
            self._close_row()
        elif tag == "table":
            self._close_row()

    def handle_data(self, data):
        if self._cell is not None:
            self._cell["t"].append(data)

    def _close_cell(self):
        if self._cell is not None and self._row is not None:
            self._cell["text"] = re.sub(r"\s+", " ", "".join(self._cell["t"])).strip()
            self._row.append(self._cell)
        self._cell = None

    def _close_row(self):
        self._close_cell()
        if self._row:
            self.rows.append(self._row)
        self._row = None

    def close(self):
        super().close()
        self._close_row()


def norm_url(url: str) -> str:
    """Misma URL aunque la web la escriba con http, www o relativa (la ruta se respeta tal cual:
    el servidor distingue mayúsculas y minúsculas)."""
    u = urllib.parse.urlparse(urllib.parse.urljoin(BASE_URL, (url or "").strip()))
    if u.netloc.lower() in ("vtrd.in", "www.vtrd.in"):
        return "https://vtrd.in" + urllib.parse.quote(urllib.parse.unquote(u.path), safe="/!'()*+,;=:@&$-_.~")
    return u.geturl()


def folder_of_url(url: str) -> Optional[str]:
    p = urllib.parse.urlparse(url).path.strip("/").split("/")
    return CARPETA_DE_RUTA.get(p[0].lower()) if p else None


def parse_list(raw: bytes, page_url: str) -> List[Dict[str, Any]]:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("cp1251", errors="replace")
    p = _RowParser()
    p.feed(text)
    p.close()
    out = []
    for cells in p.rows:
        if len(cells) < 4 or any(c["th"] for c in cells):
            continue
        zips = [h for h in cells[0]["a"] if re.search(r"\.zip$", h.split("?")[0], re.I)]
        if not zips:
            continue
        url = norm_url(urllib.parse.urljoin(page_url, zips[0].strip()))
        folder = folder_of_url(url)
        if not folder:
            continue
        rid = None
        for c in cells:
            for h in c["a"]:
                m = re.search(r"release\.php\?r=([0-9a-fA-F]+)", h)
                if m:
                    rid = m.group(1).lower()
        sec = re.sub(r"\D", "", cells[3]["text"])
        out.append({
            "url": url, "carpeta": folder,
            "titulo": html.unescape(cells[0]["text"]),
            "firma": cells[1]["text"], "version": cells[2]["text"],
            "sec": int(sec) if sec else None, "rid": rid,
        })
    return out


# ---------------------------------------------------------------------------
# Motor
# ---------------------------------------------------------------------------
def _read_json(p: str, default):
    try:
        with open(p, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(p: str, data) -> None:
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)


def _now_s() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def find_7z() -> Optional[str]:
    for c in (shutil.which("7z"), shutil.which("7za"), r"C:\Program Files\7-Zip\7z.exe",
              r"C:\Program Files (x86)\7-Zip\7z.exe"):
        if c and os.path.isfile(c):
            return c
    return None


class Vtrd:
    def __init__(self, ctx: Dict[str, Any], log: Optional[Callable[[str], None]] = None):
        self.ctx = ctx
        self._log = log
        self.lines: List[str] = []
        self.cfg = self.load_cfg()
        self._last_req = 0.0

    # ---- rutas y estado -------------------------------------------------
    def path(self, name: str) -> str:
        return os.path.join(self.ctx["data_dir"], name)

    @property
    def vtrd_dir(self) -> str:
        return os.path.join(self.ctx["fe_path"](), "04 COLECCIONES DISCO", "VTRD")

    @property
    def temp_dir(self) -> str:
        return os.path.join(self.ctx["temp_path"], "VTRD")

    def load_cfg(self) -> Dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_CFG))
        cfg.update(_read_json(self.path("vtrd.json"), {}))
        return cfg

    def save_cfg(self, new: Dict[str, Any]) -> None:
        cur = _read_json(self.path("vtrd.json"), {})
        for k in DEFAULT_CFG:
            if k in new:
                cur[k] = new[k]
        _write_json(self.path("vtrd.json"), cur)
        self.cfg = self.load_cfg()

    def load_state(self) -> Dict[str, Any]:
        st = _read_json(self.path("vtrd_estado.json"), {})
        st.setdefault("conocidos", {})     # url -> {sec, rid, titulo, firma, version, base}
        st.setdefault("pendientes", [])    # lo que está en TEMP esperando revisión
        st.setdefault("historial", [])     # resúmenes de las últimas revisiones
        return st

    def save_state(self, st: Dict[str, Any]) -> None:
        _write_json(self.path("vtrd_estado.json"), st)

    def log(self, s: str) -> None:
        self.lines.append(s)
        if self._log:
            try:
                self._log(s)
            except Exception:
                pass

    # ---- red ------------------------------------------------------------
    def get(self, url: str, timeout: int = 60) -> bytes:
        import urllib.request
        import urllib.error
        last = None
        for intento in range(3):
            dt = time.time() - self._last_req
            pausa = max(0.1, float(self.cfg.get("pausa_ms", 400)) / 1000)
            if dt < pausa:
                time.sleep(pausa - dt)
            self._last_req = time.time()
            try:
                req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": BASE_URL})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                last = e
                if e.code in (429, 500, 502, 503, 504) or 520 <= e.code <= 530:
                    time.sleep(8 * (intento + 1))
                    continue
                raise
            except Exception as e:   # red cortada, tiempo agotado...
                last = e
                time.sleep(5 * (intento + 1))
        raise last  # type: ignore[misc]

    def read_catalog(self, progress=None) -> Dict[str, Dict[str, Any]]:
        cat: Dict[str, Dict[str, Any]] = {}
        quiero = set(self.cfg.get("carpetas") or CARPETAS)
        for i, t in enumerate(LISTAS, 1):
            page = f"{BASE_URL}games.php?t={t}"
            if progress:
                progress(f"Leyendo el catálogo de vtrd.in ({i}/{len(LISTAS)}): {t}")
            rows = parse_list(self.get(page), page)
            nuevas = 0
            for r in rows:
                if r["carpeta"] in quiero and r["url"] not in cat:   # URL con mayúsculas/minúsculas tal cual
                    cat[r["url"]] = r
                    nuevas += 1
            self.log(f"  lista {t}: {len(rows)} filas ({nuevas} nuevas en el catálogo)")
            if t != "remix" and not rows:
                raise RuntimeError(f"la lista '{t}' ha salido vacía: puede que vtrd.in haya cambiado o esté caída")
        return cat

    # ---- primera vez ----------------------------------------------------
    def seed_from_tools(self) -> Dict[str, Dict[str, Any]]:
        """URLs que ya tienes según _vtrd_tools: url -> {base, carpeta}"""
        tools = os.path.join(self.vtrd_dir, "_vtrd_tools")
        out: Dict[str, Dict[str, Any]] = {}
        p = os.path.join(tools, "rename_plan.csv")
        if os.path.isfile(p):
            with open(p, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f, delimiter=";"):
                    src = (r.get("origen_web") or "").strip()
                    if not src:
                        continue
                    url = norm_url(src)
                    nuevo = (r.get("nuevo") or "").replace("\\", "/")
                    base = os.path.splitext(nuevo.split("/")[-1])[0]
                    out[url] = {"base": base, "carpeta": nuevo.split("/")[0] if "/" in nuevo else None}
        p = os.path.join(tools, "faltan.csv")
        if os.path.isfile(p):
            with open(p, encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f, delimiter=";"):
                    url = norm_url(r.get("url") or "") if (r.get("url") or "").strip() else ""
                    if url:
                        out.setdefault(url, {"base": (r.get("nombre_tosec") or "").strip(),
                                             "carpeta": (r.get("carpeta") or "").replace("\\", "/").split("/")[0],
                                             "pendiente": True})
        p = os.path.join(tools, "descargados.txt")
        hechos = set()
        if os.path.isfile(p):
            with open(p, encoding="utf-8-sig") as f:
                hechos = {norm_url(x.strip()) for x in f if x.strip()}
        for url, v in out.items():
            if v.get("pendiente") and url in hechos:
                v.pop("pendiente", None)
        return out

    # ---- revisión -------------------------------------------------------
    def run(self, simulate: bool = False, progress=None, solo: Optional[List[str]] = None) -> Dict[str, Any]:
        t0 = time.time()
        prog = progress or (lambda s: None)
        st = self.load_state()
        rep: Dict[str, Any] = {"id": datetime.now().strftime("%Y%m%d-%H%M%S"), "fecha": _now_s(),
                               "simulacion": simulate, "nuevos": [], "versiones": [], "errores": [],
                               "pendientes_siguiente": 0, "primera_vez": False, "catalogo": 0}
        self.log(f"Revisión de vtrd.in {'(SIMULACIÓN) ' if simulate else ''}- {rep['fecha']}")
        cat = self.read_catalog(prog)
        rep["catalogo"] = len(cat)
        self.log(f"Catálogo: {len(cat)} releases")
        conocidos = st["conocidos"]

        def entrada(r: Dict[str, Any], base: Optional[str] = None) -> Dict[str, Any]:
            return {"sec": r["sec"], "rid": r["rid"], "titulo": r["titulo"], "firma": r["firma"],
                    "version": r["version"], "carpeta": r["carpeta"],
                    "base": base or build_name(r["titulo"], r["firma"], r["version"], r["carpeta"])}

        if not conocidos:
            rep["primera_vez"] = True
            seed = self.seed_from_tools()
            if seed:
                self.log(f"Primera vez: {len(seed)} URLs que ya tienes según _vtrd_tools")
                faltan = 0
                for url, r in cat.items():
                    if url in seed and not seed[url].get("pendiente"):
                        conocidos[url] = entrada(r, seed[url].get("base"))
                    else:
                        faltan += 1
                self.log(f"   del catálogo actual, {faltan} no están en tus listas: se tratan como novedades")
                if faltan > 500:
                    raise RuntimeError(
                        f"primera revisión: {faltan} releases del catálogo no casan con tus listas de _vtrd_tools; "
                        "parece que las URLs no se leen igual. No se ha guardado nada (revisa el registro)")
            else:
                self.log("Primera vez y no encuentro _vtrd_tools: todo el catálogo actual se da por visto")
                for url, r in cat.items():
                    conocidos[url] = entrada(r)
                if not simulate:
                    st["ultima"] = rep["fecha"]
                    self.save_state(st)
                rep["log"] = self.lines
                return rep

        # qué hay de nuevo
        en_temp = {p["url"] for p in st["pendientes"]}
        nuevos, versiones = [], []
        for url, r in cat.items():
            if solo and url not in solo:
                continue
            k = conocidos.get(url)
            if url in en_temp:
                continue
            if not k:
                nuevos.append(r)
            elif ((k.get("sec") and r["sec"] and k["sec"] != r["sec"])
                  or (k.get("rid") and r["rid"] and k["rid"] != r["rid"])):
                versiones.append((r, k))
            elif not k.get("rid") and r["rid"]:
                k["rid"] = r["rid"]          # completar datos sin que cuente como cambio
                if not k.get("sec"):
                    k["sec"] = r["sec"]
        self.log(f"Novedades: {len(nuevos)} nuevos, {len(versiones)} con versión nueva")

        excluir = [x.lower() for x in (self.cfg.get("excluir") or [])]
        todo = [(r, None) for r in nuevos] + versiones
        maxv = int(self.cfg.get("max_por_vuelta") or 80)
        if len(todo) > maxv:
            rep["pendientes_siguiente"] = len(todo) - maxv
            self.log(f"   hay más de {maxv}: el resto ({len(todo) - maxv}) queda para la siguiente revisión")
            todo = todo[:maxv]

        for n, (r, k) in enumerate(todo, 1):
            base = build_name(r["titulo"], r["firma"], r["version"], r["carpeta"])
            item = {"url": r["url"], "carpeta": r["carpeta"], "letra": letter_of(base), "base": base,
                    "titulo_web": r["titulo"], "firma": r["firma"], "version_tr": r["version"], "sec": r["sec"],
                    "rid": r["rid"], "tipo": "version" if k else "nuevo", "fecha": rep["fecha"], "archivos": []}
            if k:
                item["anterior"] = {"base": k.get("base"), "sec": k.get("sec"), "titulo": k.get("titulo")}
                item["anterior"]["archivos"] = self.find_local(k.get("base"), r["carpeta"])
            low = base.lower()
            if any(x in low for x in excluir):
                self.log(f"   excluido por etiqueta: {base}")
                if not simulate:
                    conocidos[r["url"]] = entrada(r, base)
                continue
            prog(f"Descargando {n}/{len(todo)}: {base}")
            if simulate:
                (rep["versiones"] if k else rep["nuevos"]).append(item)
                continue
            try:
                item["archivos"] = self.download(r, base)
                st["pendientes"].append(item)
                conocidos[r["url"]] = entrada(r, base)
                (rep["versiones"] if k else rep["nuevos"]).append(item)
                self.log(f"   {'VERSIÓN NUEVA' if k else 'NUEVO'}: {base}  -> {', '.join(a['nombre'] for a in item['archivos'])}")
            except Exception as e:
                msg = f"{r['url']}: {e}"
                rep["errores"].append(msg)
                self.log(f"   ERROR {msg}")

        if not simulate:
            st["ultima"] = rep["fecha"]
            resumen = {k2: rep[k2] for k2 in ("id", "fecha", "catalogo")}
            resumen.update({"nuevos": len(rep["nuevos"]), "versiones": len(rep["versiones"]),
                            "errores": len(rep["errores"])})
            st["historial"] = ([resumen] + st["historial"])[:30]
            self.save_state(st)
        self.log(f"Terminado en {time.time() - t0:.0f} s")
        rep["log"] = self.lines
        return rep

    # ---- descarga --------------------------------------------------------
    def download(self, r: Dict[str, Any], base: str) -> List[Dict[str, Any]]:
        raw = self.get(r["url"], timeout=120)
        dest_rel = os.path.join(r["carpeta"], letter_of(base))
        dest = os.path.join(self.temp_dir, dest_rel)
        col = os.path.join(self.vtrd_dir, dest_rel)
        os.makedirs(dest, exist_ok=True)
        files = self._unzip(raw)
        out = []
        for inner, data in files:
            ext = os.path.splitext(inner)[1].lower()
            if len(files) == 1:
                b = base
            else:
                b = base + "[" + re.sub(r'[\\/:*?"<>|\[\]]', "_", os.path.splitext(os.path.basename(inner))[0]) + "]"
            nombre = free_name([dest, col], b, ext)
            with open(os.path.join(dest, nombre), "wb") as f:
                f.write(data)
            out.append({"nombre": nombre, "interno": inner, "bytes": len(data),
                        "temp": os.path.join(dest_rel, nombre), "deseado": b + ext})
        if not out:
            raise RuntimeError("el zip está vacío")
        return out

    def _unzip(self, raw: bytes) -> List[Tuple[str, bytes]]:
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:   # Python abre también LZMA (método 14)
                return [(i.filename.split("/")[-1], z.read(i)) for i in z.infolist()
                        if not i.is_dir() and i.filename.split("/")[-1]]
        except (NotImplementedError, zipfile.BadZipFile, RuntimeError) as e:
            seven = find_7z()
            if not seven:
                raise RuntimeError(f"no se puede descomprimir ({e}) y no encuentro 7-Zip")
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                zp = os.path.join(td, "a.zip")
                with open(zp, "wb") as f:
                    f.write(raw)
                outd = os.path.join(td, "out")
                subprocess.run([seven, "x", "-y", f"-o{outd}", zp], capture_output=True, check=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                res = []
                for root, _, fs in os.walk(outd):
                    for fn in fs:
                        with open(os.path.join(root, fn), "rb") as f:
                            res.append((fn, f.read()))
                return res

    # ---- colección -------------------------------------------------------
    def find_local(self, base: Optional[str], carpeta: str) -> List[str]:
        """Archivos de la colección que corresponden a ese nombre (con [a], [interno]... detrás)."""
        if not base:
            return []
        d = os.path.join(self.vtrd_dir, carpeta, letter_of(base))
        try:
            names = os.listdir(d)
        except OSError:
            return []
        low = base.lower()
        return sorted(os.path.join(carpeta, letter_of(base), n) for n in names
                      if os.path.splitext(n)[0].lower() == low
                      or (n.lower().startswith(low) and n[len(low):len(low) + 1] == "["))

    def _pop_pending(self, st, url):
        for i, p in enumerate(st["pendientes"]):
            if p["url"] == url:
                return st["pendientes"].pop(i)
        return None

    def to_collection(self, url: str, sustituir: bool = False) -> Dict[str, Any]:
        """Mueve los archivos de TEMP\\VTRD a la colección. Con sustituir, la versión anterior
        se aparta a TEMP\\VTRD\\_SUSTITUIDOS (no se borra nada)."""
        st = self.load_state()
        item = next((p for p in st["pendientes"] if p["url"] == url), None)
        if not item:
            raise RuntimeError("ya no está pendiente")
        movidos, apartados = [], []
        if sustituir and item.get("anterior"):
            for rel in self.find_local(item["anterior"].get("base"), item["carpeta"]):
                src = os.path.join(self.vtrd_dir, rel)
                dd = os.path.join(self.temp_dir, "_SUSTITUIDOS", os.path.dirname(rel))
                os.makedirs(dd, exist_ok=True)
                b, e = os.path.splitext(os.path.basename(rel))
                dst = os.path.join(dd, free_name([dd], b, e))
                shutil.move(src, dst)
                apartados.append(rel)
        for a in item["archivos"]:
            src = os.path.join(self.temp_dir, a["temp"])
            if not os.path.isfile(src):
                raise RuntimeError(f"no encuentro en TEMP: {a['temp']}")
            dd = os.path.join(self.vtrd_dir, os.path.dirname(a["temp"]))
            os.makedirs(dd, exist_ok=True)
            # el nombre previsto (sin el [a] que se le puso en TEMP si chocaba con la versión anterior)
            b, e = os.path.splitext(a.get("deseado") or os.path.basename(a["temp"]))
            nombre = free_name([dd], b, e)
            shutil.move(src, os.path.join(dd, nombre))
            movidos.append(os.path.join(os.path.dirname(a["temp"]), nombre))
        self._pop_pending(st, url)
        st.setdefault("pasados", []).insert(0, {"url": url, "fecha": _now_s(), "archivos": movidos,
                                                "apartados": apartados})
        st["pasados"] = st["pasados"][:300]
        self.save_state(st)
        self._log_move(movidos, apartados)
        return {"movidos": movidos, "apartados": apartados}

    def discard(self, url: str) -> None:
        """Quita de TEMP lo descargado (sigue apuntado como visto: no se vuelve a bajar)."""
        st = self.load_state()
        item = self._pop_pending(st, url)
        if item:
            for a in item["archivos"]:
                try:
                    os.remove(os.path.join(self.temp_dir, a["temp"]))
                except OSError:
                    pass
        self.save_state(st)

    def forget(self, url: str) -> None:
        """Olvida una URL: en la próxima revisión se vuelve a descargar."""
        st = self.load_state()
        st["conocidos"].pop(url, None)
        self.save_state(st)

    def rename_pending(self, url: str, temp_rel: str, new_name: str) -> str:
        new_name = new_name.strip()
        if not new_name or re.search(r'[\\/:*?"<>|]', new_name):
            raise RuntimeError("nombre no válido")
        st = self.load_state()
        item = next((p for p in st["pendientes"] if p["url"] == url), None)
        if not item:
            raise RuntimeError("ya no está pendiente")
        a = next((x for x in item["archivos"] if x["temp"] == temp_rel), None)
        if not a:
            raise RuntimeError("no encuentro ese archivo")
        ext = os.path.splitext(a["nombre"])[1]
        if not new_name.lower().endswith(ext):
            new_name += ext
        # la letra puede cambiar con el nombre
        carpeta = item["carpeta"]
        new_rel = os.path.join(carpeta, letter_of(new_name), new_name)
        src = os.path.join(self.temp_dir, a["temp"])
        dst = os.path.join(self.temp_dir, new_rel)
        if os.path.exists(dst) or os.path.exists(os.path.join(self.vtrd_dir, new_rel)):
            raise RuntimeError("ya existe un archivo con ese nombre")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        a.update({"nombre": new_name, "temp": new_rel, "deseado": new_name})
        item["letra"] = letter_of(new_name)
        self.save_state(st)
        return new_name

    def _log_move(self, movidos, apartados) -> None:
        try:
            d = self.ctx.get("logs_dir")
            if not d:
                return
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "VTRD_pasados_a_coleccion.txt"), "a", encoding="utf-8") as f:
                for m in movidos:
                    f.write(f"{_now_s()}\tAÑADIDO\t{m}\n")
                for m in apartados:
                    f.write(f"{_now_s()}\tAPARTADO a TEMP\\VTRD\\_SUSTITUIDOS\t{m}\n")
        except OSError:
            pass


def telegram_summary(rep: Dict[str, Any]) -> str:
    n, v = rep.get("nuevos") or [], rep.get("versiones") or []
    if not (n or v or rep.get("errores")):
        return ""
    out = [f"<b>VTRD</b>: {len(n)} nuevo(s), {len(v)} versión(es) nueva(s)"]
    for it in (n + v)[:40]:
        out.append(("🆕 " if it["tipo"] == "nuevo" else "🔄 ") + html.escape(it["base"]) + f"  <i>({it['carpeta']})</i>")
    if len(n) + len(v) > 40:
        out.append(f"... y {len(n) + len(v) - 40} más")
    if rep.get("errores"):
        out.append(f"⚠ {len(rep['errores'])} error(es) al descargar")
    out.append("Están en TEMP\\VTRD: revísalos en la pestaña VTRD.")
    return "\n".join(out)
