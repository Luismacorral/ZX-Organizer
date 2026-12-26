# -*- coding: utf-8 -*-
"""
novedades.py — Novedades de itch.io para ZX Organizer.

Flujo de cada revisión:
  1. Fuentes   : feeds RSS de itch.io (tag, autor...), páginas de juego sueltas o webs
                 cualquiera que enlacen a itch.io (opcionalmente siguiendo sus artículos).
  2. Juegos    : para cada juego nuevo (o con archivos nuevos) se leen su data.json y su
                 página: título, autores, fecha, idiomas, etiquetas, descripción, precio.
  3. Descarga  : solo gratis / "pon tu precio" con mínimo 0. Con la clave API de itch.io
                 (recomendado) o, si no hay clave, por el mismo camino que el navegador.
                 Se guardan los originales en la caché y los archivos de Spectrum
                 (también los que vienen dentro de .zip) se copian a TEMP.
  4. TOSEC     : nombre "Título vX (Año)(Editor)(Máquina)(Idiomas)[marcas].ext".
  5. Destino   : los destinos normales (AÑOS, ALFABETO...), los aprendidos de tu colección
                 (AUTORES, SELECCIONES...), reglas por palabras clave y, si dudan, Claude.
  6. Aviso     : resumen por Telegram. Todo queda en TEMP para moverlo con la Copia rápida.

Solo usa la biblioteca estándar de Python (no hay que instalar nada).
"""
from __future__ import annotations

import datetime as _dt
import email.utils
import gzip
import hashlib
import html as _html
import http.cookiejar
import io
import json
import os
import re
import shutil
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from typing import Any, Callable, Dict, List, Optional, Tuple

import smart_dest as sd

VERSION = "novedades-v1"

# ---------------------------------------------------------------------------
# Configuración por defecto (se guarda en %APPDATA%\ZXOrganizer\novedades.json)
# ---------------------------------------------------------------------------
DEFAULT_CFG: Dict[str, Any] = {
    "fuentes": [
        # Una por línea en la pestaña. Admite:
        #   - feeds de itch.io (cualquier listado + ".xml")
        #   - páginas de un juego: https://autor.itch.io/juego
        #   - webs que enlazan a itch.io; con " | seguir: <texto>" entra también en los
        #     artículos de esa web cuya dirección contenga <texto>
        "https://itch.io/games/newest/tag-zx-spectrum.xml",
        "https://www.spectrumandretronews.es/",
        "https://planetasinclair.blogspot.com/",
        "https://wingsoverscotland.com/gaming/repairshop.html | directo | mod: Stuart Campbell & Claude AI",
        "https://outsoftware.it/games/#sinclair-zx-spectrum-128k | directo | editor: Outsoftware | idiomas: IT,EN",
    ],
    "itch_api_key": "",
    "telegram_token": "",
    "telegram_chat_id": "",
    "telegram_activo": True,
    "anthropic_api_key": "",
    "anthropic_modelo": "claude-haiku-5-5",
    "ia_activa": True,
    # Lo publicado (o actualizado) hasta esta fecha, incluida, se da por conocido: se apunta
    # pero no se descarga. Vacío = la primera revisión pone "ayer".
    "al_dia_hasta": "",
    # Muro de itch.io (https://itch.io/my-feed): actualizaciones de los autores y juegos que
    # sigues. Necesita la cookie de sesión de tu navegador (itch.io no da RSS del muro).
    "muro_activo": True,
    "itch_cookie": "",
    "muro_urls": ["https://itch.io/my-feed", "https://itch.io/my-feed?filter=posts"],
    "max_juegos_por_vuelta": 40,
    "carpeta_destino": "",          # vacío = TEMP de ZX Organizer
    "max_mb_por_archivo": 80,
    "pausa_segundos": 1.5,         # cortesía entre peticiones a la misma web
    "orden_idiomas": ["ES", "EN"], # el resto, detrás en orden alfabético
    "idiomas": {
        "english": "EN", "spanish": "ES", "español": "ES", "castellano": "ES",
        "portuguese (brazil)": "PT-BR", "portuguese": "PT", "português": "PT",
        "italian": "IT", "french": "FR", "german": "DE", "russian": "RU", "polish": "PL",
        "czech": "CZ", "slovak": "SK", "hungarian": "HU", "catalan": "CA", "galician": "GL",
        "basque": "EU", "dutch": "NL", "greek": "GR", "swedish": "SV", "norwegian": "NO",
        "danish": "DA", "finnish": "FI", "ukrainian": "UK", "turkish": "TR", "japanese": "JA",
    },
    # Reglas por palabras clave (en título, etiquetas o descripción) -> carpeta con
    # significado de FE. Solo se usan si la carpeta existe en tu colección.
    "reglas": [
        {"si": r"\bMPAGD\b|multi[- ]platform arcade game designer", "carpeta": "_MOTORES & IA/MPAGD"},
        {"si": r"\bAGD\b|arcade game designer", "carpeta": "_MOTORES & IA/AGD"},
        {"si": r"churrera|\bMK1\b|\bMK2\b|mojon twins engine|\bMTE\b", "carpeta": "_MOTORES & IA/LA CHURRERA"},
        {"si": r"\bbifrost\b", "carpeta": "_MOTORES & IA/BIFROST"},
        {"si": r"\bnirvana\b", "carpeta": "_MOTORES & IA/NIRVANA"},
        {"si": r"zx game maker", "carpeta": "_MOTORES & IA/ZX GAME MAKER GAMES"},
        {"si": r"3d game maker", "carpeta": "_MOTORES & IA/3D GAME MAKER"},
        {"si": r"\bboriel\b|zx ?basic\b", "carpeta": "_BORIEL BASIC GAMES"},
        {"si": r"claude ai|chatgpt|made with ai|hecho con ia|\bIA'\d\d", "carpeta": "_MOTORES & IA/IA"},
        {"si": r"text adventure|aventura conversacional|interactive fiction|\bPAWs\b|\bDAAD\b|\bthe quill\b",
         "carpeta": "TEMATICAS/CONVERSACIONALES"},
    ],
}

SPECTRUM_FILES = {".tap", ".tzx", ".z80", ".sna", ".dsk", ".trd", ".scl", ".mgt", ".pzx", ".szx",
                  ".slt", ".csw", ".mdr", ".rom", ".hdf", ".img"}
ARCHIVES = {".zip"}
OTHER_ARCHIVES = {".rar", ".7z", ".gz", ".tgz"}
NOT_SPECTRUM = {".exe", ".msi", ".apk", ".dmg", ".app", ".deb", ".rpm", ".appimage", ".x86_64", ".pck", ".jar"}

SPECTRUM_TEXT = re.compile(r"spectrum|\bzx\b|speccy|\b(48|128)\s?k\b|sinclair", re.I)
OTHER_SYSTEMS = re.compile(r"amstrad|\bcpc\b|gx4000|\bmsx\b|\bc64\b|commodore|\batari\b|\bnes\b|famicom|game ?boy|"
                           r"mega ?drive|genesis|master system|\bsega\b|amiga|\bpc[ -]?(ega|vga|cga)\b|\bms-?dos\b|\bvic-?20\b|"
                           r"\bbbc micro\b|\boric\b|dragon 32|\bcoco\b|\bpico-?8\b|snes|\bgba\b|playdate", re.I)
NEXT_TEXT = re.compile(r"spectrum\s*next|zx\s*next|\bnext\s*\d\s*mb|[\(\[&]\s*next\s*[\)\]]|&\s*next\b|nextzxos|\bnext only", re.I)
CLASSIC_TEXT = re.compile(r"\b(16|48|128)\s?k\b|\+2a?\b|\+3\b", re.I)
NEXT_FILES = {".nex", ".snx"}


def next_only(text: str) -> bool:
    """Juego solo para ZX Spectrum Next (se ignoran todos)."""
    return bool(NEXT_TEXT.search(text or "")) and not CLASSIC_TEXT.search(text or "")


UNAMBIGUOUS = {".tap", ".tzx", ".z80", ".sna", ".pzx", ".szx", ".trd", ".scl", ".mgt", ".slt", ".csw", ".mdr"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:128.0) Gecko/20100101 Firefox/128.0"
ITCH_GAME_RE = re.compile(r"https?://([a-z0-9][a-z0-9-]*)\.itch\.io/([a-z0-9][a-z0-9_-]*)", re.I)
ITCH_NOT_USERS = {"www", "static", "img", "itch", "api", "s3", "html", "html-classic", "w", "v6p9d9t4"}
ITCH_NOT_SLUGS = {"devlog", "devlogs", "community", "rss", "feed", "purchase", "download", "data.json"}


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------
def _now() -> float:
    return time.time()


def _ts(t: Optional[float] = None) -> str:
    return _dt.datetime.fromtimestamp(t or _now()).strftime("%Y-%m-%d %H:%M")


def _read_json(path: str, default):
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return default


def _write_json(path: str, data) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def _strip_tags(s: str) -> str:
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s or "")
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = _html.unescape(s)
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def normalize_game_url(url: str) -> Optional[str]:
    m = ITCH_GAME_RE.match((url or "").strip())
    if not m:
        return None
    user, slug = m.group(1).lower(), m.group(2).lower()
    if user in ITCH_NOT_USERS or slug in ITCH_NOT_SLUGS:
        return None
    return f"https://{user}.itch.io/{slug}"


def _safe_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name or "").strip().rstrip(".")
    return name or "archivo"


# ---------------------------------------------------------------------------
# HTTP con cookies, pausas y reintentos
# ---------------------------------------------------------------------------
class Web:
    def __init__(self, pause: float = 1.5, log: Optional[Callable[[str], None]] = None):
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.pause = pause
        self._last: Dict[str, float] = {}
        self.log = log or (lambda s: None)

    def set_cookie(self, raw: str) -> None:
        """Acepta 'valor', 'itchio=valor' o la cabecera Cookie entera copiada del navegador."""
        raw = (raw or "").strip()
        if not raw:
            return
        pairs = [x.strip() for x in raw.split(";") if x.strip()] if "=" in raw else [f"itchio={raw}"]
        for pr in pairs:
            if "=" not in pr:
                continue
            k, v = pr.split("=", 1)
            c = http.cookiejar.Cookie(0, k.strip(), v.strip(), None, False, ".itch.io", True, True, "/", True,
                                      True, None, False, None, None, {})
            self.cj.set_cookie(c)

    def _wait(self, url: str) -> None:
        host = urllib.parse.urlparse(url).netloc.split(".")[-2:]
        host = ".".join(host)
        dt = _now() - self._last.get(host, 0)
        if dt < self.pause:
            time.sleep(self.pause - dt)
        self._last[host] = _now()

    def request(self, url: str, data: Optional[Dict[str, str]] = None, headers: Optional[Dict[str, str]] = None,
                secret_headers: Optional[Dict[str, str]] = None, timeout: int = 40, stream: bool = False):
        body = urllib.parse.urlencode(data).encode() if data is not None else None
        last_err = None
        for attempt in range(3):
            self._wait(url)
            req = urllib.request.Request(url, data=body, headers={"User-Agent": UA, "Accept-Language": "en,es;q=0.8"})
            for k, v in (headers or {}).items():
                req.add_header(k, v)
            for k, v in (secret_headers or {}).items():
                req.add_unredirected_header(k, v)   # no se reenvía al CDN en las redirecciones
            try:
                resp = self.opener.open(req, timeout=timeout)
                if stream:
                    return resp
                raw = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                return resp.status, resp.headers, raw, resp.geturl()
            except urllib.error.HTTPError as e:
                last_err = e
                if e.code in (429, 500, 502, 503, 504) or 520 <= e.code <= 530:   # 52x: itch.io (Cloudflare) caído un momento
                    wait = 10 * (attempt + 1)
                    self.log(f"   la web responde {e.code}; espero {wait}s y reintento")
                    time.sleep(wait)
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last_err = e
                time.sleep(5 * (attempt + 1))
        raise last_err  # type: ignore[misc]

    def text(self, url: str, **kw) -> str:
        _s, h, raw, _u = self.request(url, **kw)
        cs = "utf-8"
        m = re.search(r"charset=([\w-]+)", h.get("Content-Type", "") or "")
        if m:
            cs = m.group(1)
        return raw.decode(cs, errors="replace")

    def json(self, url: str, **kw):
        return json.loads(self.text(url, **kw))

    def download(self, url: str, dest_dir: str, fallback_name: str, max_bytes: int,
                 secret_headers: Optional[Dict[str, str]] = None) -> str:
        resp = self.request(url, secret_headers=secret_headers, stream=True, timeout=120)
        name = None
        cd = resp.headers.get("Content-Disposition") or ""
        m = re.search(r"filename\*=UTF-8''([^;]+)", cd) or re.search(r'filename="?([^";]+)"?', cd)
        if m:
            name = urllib.parse.unquote(m.group(1))
        if not name:
            name = os.path.basename(urllib.parse.urlparse(resp.geturl()).path) or fallback_name
        name = _safe_filename(fallback_name or name) if fallback_name else _safe_filename(name)
        os.makedirs(dest_dir, exist_ok=True)
        path = os.path.join(dest_dir, name)
        total = 0
        with open(path + ".part", "wb") as f:
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    f.close()
                    os.remove(path + ".part")
                    raise ValueError(f"más grande de {max_bytes // (1 << 20)} MB: no se descarga")
                f.write(chunk)
        os.replace(path + ".part", path)
        return path


# ---------------------------------------------------------------------------
# Lectura de la página de un juego de itch.io
# ---------------------------------------------------------------------------
# Etiquetas de la tabla "Más información" en español (si tu cuenta de itch.io está en español)
INFO_LABELS = {
    "publicado": "published", "actualizado": "updated", "fecha de lanzamiento": "release date",
    "fecha de publicación": "release date", "autor": "author", "autores": "authors", "etiquetas": "tags",
    "idiomas": "languages", "idioma": "languages", "plataformas": "platforms", "estado": "status",
    "género": "genre", "genero": "genre", "hecho con": "made with", "creado con": "made with",
    "valoración": "rating", "divulgación de ia": "ai disclosure", "uso de ia": "ai disclosure",
}


class _GamePageParser(HTMLParser):
    """Saca de la página: descripción, tabla 'More information', lista de archivos,
    csrf y textos del botón de compra. Tolerante a cambios menores del HTML."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.csrf = ""
        self.title = ""
        self.og_title = ""
        self.desc_parts: List[str] = []
        self.info: Dict[str, Dict[str, Any]] = {}
        self.uploads: List[Dict[str, Any]] = []
        self.buy_text: List[str] = []
        self._stack: List[Tuple[str, str]] = []     # (tag, clase)
        self._desc_depth = 0
        self._in_title = False
        self._in_info = False
        self._row: List[Dict[str, Any]] = []
        self._cell: Optional[Dict[str, Any]] = None
        self._upload: Optional[Dict[str, Any]] = None
        self._upload_depth = 0
        self._in_name = False
        self._in_size = False
        self._in_buy = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        self._stack.append((tag, cls))
        depth = len(self._stack)
        if tag == "meta":
            if a.get("name") == "csrf_token":
                self.csrf = a.get("value") or ""
            if a.get("property") == "og:title":
                self.og_title = a.get("content") or ""
        if tag == "h1" and "game_title" in cls:
            self._in_title = True
        if "formatted_description" in cls and not self._desc_depth:
            self._desc_depth = depth
        if "game_info_panel_widget" in cls:
            self._in_info = True
        if self._in_info:
            if tag == "tr":
                self._row = []
            elif tag == "td":
                self._cell = {"text": "", "links": [], "titles": []}
            elif tag == "a" and self._cell is not None:
                self._cell["links"].append(a.get("href") or "")
            elif tag == "abbr" and self._cell is not None and a.get("title"):
                self._cell["titles"].append(a.get("title"))
        if tag == "div" and re.search(r"(^|\s)upload(\s|$)", cls):
            self._upload = {"id": None, "filename": "", "size": "", "platforms": []}
            self._upload_depth = depth
        if self._upload is not None:
            if a.get("data-upload_id"):
                self._upload["id"] = a.get("data-upload_id")
            if tag == "strong" and "name" in cls:
                self._in_name = True
                if a.get("title"):
                    self._upload["filename"] = a.get("title")
            if "file_size" in cls:
                self._in_size = True
            if "icon-" in cls and tag in ("span", "i"):
                for p in ("windows", "apple", "tux", "android", "html5"):
                    if f"icon-{p}" in cls:
                        self._upload["platforms"].append(p)
        if "buy_row" in cls or "buy_message" in cls or "button_message" in cls or "buy_btn" in cls:
            self._in_buy = depth

    def handle_endtag(self, tag):
        depth = len(self._stack)
        if self._in_title and tag == "h1":
            self._in_title = False
        if self._desc_depth and tag in ("p", "div", "li", "br", "h1", "h2", "h3", "h4"):
            self.desc_parts.append("\n")
        if self._desc_depth and depth == self._desc_depth:
            self._desc_depth = 0
        if self._in_info:
            if tag == "td" and self._cell is not None:
                self._row.append(self._cell)
                self._cell = None
            elif tag == "tr" and len(self._row) >= 2:
                label = self._row[0]["text"].strip().rstrip(":").lower()
                label = INFO_LABELS.get(label, label)   # la página sale en el idioma de tu cuenta
                v = self._row[1]
                self.info[label] = {"text": re.sub(r"\s+", " ", v["text"]).strip(),
                                    "links": v["links"], "titles": v["titles"]}
            elif tag == "table":
                self._in_info = False
        if self._upload is not None and depth == self._upload_depth:
            if self._upload.get("id") or self._upload.get("filename"):
                self.uploads.append(self._upload)
            self._upload = None
        if tag == "strong":
            self._in_name = False
        if self._in_size and tag == "span":
            self._in_size = False
        if self._in_buy and depth == self._in_buy:
            self._in_buy = 0
        if self._stack:
            self._stack.pop()

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        if self._desc_depth:
            self.desc_parts.append(data)
        if self._cell is not None:
            self._cell["text"] += data
        if self._upload is not None:
            if self._in_name and not self._upload["filename"]:
                self._upload["filename"] = data.strip()
            if self._in_size and data.strip():
                self._upload["size"] = data.strip()
        if self._in_buy and data.strip():
            self.buy_text.append(data.strip())


def parse_game_page(html_text: str) -> Dict[str, Any]:
    p = _GamePageParser()
    try:
        p.feed(html_text)
    except Exception:
        pass
    desc = re.sub(r"[ \t]+", " ", "".join(p.desc_parts))
    desc = re.sub(r"\n\s*\n+", "\n", desc).strip()
    seen, ups = set(), []
    for u in p.uploads:
        k = u.get("id") or u.get("filename")
        if k in seen:
            continue
        seen.add(k)
        ups.append(u)
    return {"csrf": p.csrf, "title": (p.title or p.og_title).strip(), "description": desc,
            "info": p.info, "uploads": ups, "buy_text": " ".join(p.buy_text)}


_MON = {"jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10,
        "nov": 11, "dec": 12, "ene": 1, "abr": 4, "ago": 8, "dic": 12, "set": 9}


def _parse_itch_date(s: str) -> Optional[_dt.date]:
    """'20 November 2026 @ 14:18 UTC', 'Nov 20, 2026', '2026-11-20T14:18:00Z'... sin depender del
    idioma de Windows (strptime con %B falla si el sistema está en español)."""
    s = (s or "").strip()
    m = re.search(r"((?:19|20)\d\d)-(\d\d)-(\d\d)", s)
    if m:
        try:
            return _dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:de\s+)?([A-Za-zé]{3,})\.?,?\s+(?:de\s+)?((?:19|20)\d\d)", s)
    if m and m.group(2)[:3].lower() in _MON:
        try:
            return _dt.date(int(m.group(3)), _MON[m.group(2)[:3].lower()], int(m.group(1)))
        except ValueError:
            pass
    m = re.search(r"\b([A-Za-z]{3,})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d\d)", s)
    if m and m.group(1)[:3].lower() in _MON:
        try:
            return _dt.date(int(m.group(3)), _MON[m.group(1)[:3].lower()], int(m.group(2)))
        except ValueError:
            pass
    return None   # mejor sin fecha que una fecha inventada

# ---------------------------------------------------------------------------
# Reglas TOSEC
# ---------------------------------------------------------------------------
ARTICLES = {"the", "a", "an", "el", "la", "los", "las", "lo", "il", "le", "les", "der", "die", "das", "un", "una"}
_PLATFORM_PATTERNS = [
    r"\s*[\(\[]\s*(?:for\s+(?:the\s+)?)?(?:sinclair\s+)?zx[\s-]*spectrum[^\)\]]*[\)\]]",
    r"\s*[\(\[]\s*(?:spectrum|zx|48k|128k|\+3|zx\s*next|spectrum\s*next)\s*[\)\]]",
    r"\s*[-–—:|/]\s*(?:for\s+(?:the\s+)?)?(?:sinclair\s+)?zx[\s-]*spectrum.*$",
    r"\s+(?:for|para)\s+(?:the\s+|el\s+)?(?:sinclair\s+)?zx[\s-]*spectrum.*$",
    r"\s+(?:sinclair\s+)?zx[\s-]*spectrum(?:\s+(?:48k|128k|next|version|edition|port))?\s*$",
    r"\s+\((?:48k|128k|48k/128k)\)\s*$",
]


def tosec_title(raw: str) -> Tuple[str, Optional[str]]:
    """Devuelve (título TOSEC, versión) a partir del título de itch.io."""
    t = _html.unescape(raw or "").strip()
    for pat in _PLATFORM_PATTERNS:
        t = re.sub(pat, "", t, flags=re.I).strip()
    version = None
    m = re.search(r"\s+[\(\[]?v(?:er(?:sion)?\.?)?\s*(\d+(?:\.\d+)*[a-z]?)[\)\]]?\s*$", t, flags=re.I)
    if m:
        version = "v" + m.group(1)
        t = t[: m.start()].strip()
    t = t.replace("：", ":")
    t = re.sub(r"\s*:\s*", " - ", t)
    t = re.sub(r"\s+[–—]\s+", " - ", t)
    t = re.sub(r"[\(\)\[\]]", "", t)            # TOSEC: sin paréntesis ni corchetes en el título
    t = re.sub(r'[<>"/\\|?*]', "", t)
    t = t.replace("’", "'").replace("‘", "'").replace("“", "").replace("”", "")
    t = re.sub(r"\s+", " ", t).strip(" -.")
    if t.islower():                               # todo en minúsculas -> Primera en mayúscula
        small = {"de", "del", "la", "el", "y", "en", "of", "the", "and", "a", "in", "on", "to", "los", "las"}
        t = " ".join(w if (i and w in small) else w[:1].upper() + w[1:] for i, w in enumerate(t.split(" ")))
    if t.isupper() and len(t) > 4:               # TODO EN MAYÚSCULAS -> Tipo Título
        t = " ".join(w if (len(w) <= 3 and w.isalpha() and w not in ("THE", "AND", "OF")) or any(c.isdigit() for c in w)
                     else w.capitalize() for w in t.split(" "))
    words = t.split(" ")
    if len(words) > 1 and words[0].lower() in ARTICLES and not t.lower().startswith(("a-", "the end")):
        art = words[0]
        rest = " ".join(words[1:])
        rest = rest[:1].upper() + rest[1:]
        # "The Sentinel - Revenge" -> "Sentinel, The - Revenge"
        if " - " in rest:
            a, b = rest.split(" - ", 1)
            t = f"{a}, {art} - {b}"
        else:
            t = f"{rest}, {art}"
    return t, version


def _machine_from_text(text: str) -> Optional[str]:
    s = (text or "").lower()
    has48 = bool(re.search(r"\b48\s?k\b|48k/|/48k|\b48 kb", s))
    has128 = bool(re.search(r"\b128\s?k\b|128k/|/128k|\+2a?\b|\b128 kb", s))
    has16 = bool(re.search(r"\b16\s?k\b", s))
    hasp3 = bool(re.search(r"\+3\b|plus ?3|\+3e\b", s))
    if re.search(r"(only|solo|requires?|necesita|exclusiv\w*)\s+(a\s+|un\s+)?(zx\s*)?(spectrum\s*)?128", s):
        return "128K"
    if re.search(r"128\s?k?\s*(only|solo|únicamente)", s):
        return "128K"
    if has48 and has128:
        return "48K-128K"
    if has128:
        return "128K"
    if has48:
        return "48K"
    if hasp3:
        return "+3"
    if has16:
        return "16K"
    return None


def _machine_from_filename(fn: str) -> Optional[str]:
    s = os.path.splitext(fn.lower())[0]
    if re.search(r"128k|(^|[_\-.a-z])128([_\-.]|$)", s):
        return "128K"
    if re.search(r"48k|(^|[_\-.a-z])48([_\-.]|$)", s):
        return "48K"
    if re.search(r"(^|[^0-9])16k", s):
        return "16K"
    if re.search(r"\+3|plus3|p3\b", s):
        return "+3"
    return None


_LANG_FILE = [
    (r"(^|[^a-z])(es|esp|spa|spanish|castellano|espanol|español|cas)([^a-z]|$)", "ES"),
    (r"(^|[^a-z])(en|eng|english|ing|ingles)([^a-z]|$)", "EN"),
    (r"(^|[^a-z])(pt|por|portugues|portuguese)([^a-z]|$)", "PT"),
    (r"(^|[^a-z])(it|ita|italian|italiano)([^a-z]|$)", "IT"),
    (r"(^|[^a-z])(fr|fra|french|francais)([^a-z]|$)", "FR"),
    (r"(^|[^a-z])(de|ger|deu|german|deutsch)([^a-z]|$)", "DE"),
    (r"(^|[^a-z])(ru|rus|russian)([^a-z]|$)", "RU"),
    (r"(^|[^a-z])(pl|pol|polish)([^a-z]|$)", "PL"),
    (r"(^|[^a-z])(cat|catala|catalan)([^a-z]|$)", "CA"),
]


def _langs_from_filename(fn: str) -> List[str]:
    s = os.path.splitext(fn.lower())[0].replace("_", " ").replace("-", " ").replace(".", " ")
    out = []
    for pat, code in _LANG_FILE:
        if re.search(pat, s):
            out.append(code)
    return out


def order_langs(codes: List[str], order: List[str]) -> List[str]:
    codes = list(dict.fromkeys(c.upper() for c in codes if c))
    first = [c for c in order if c in codes]
    return first + sorted(c for c in codes if c not in first)


def build_tosec_name(title: str, version: Optional[str], year: Optional[int], publishers: List[str],
                     machine: Optional[str], langs: List[str], ext: str, extra: str = "") -> str:
    pub = " - ".join(p for p in publishers if p) or "-"
    pub = re.sub(r"[\(\)\[\]]", "", pub)
    date = str(year) if year else "19xx"
    name = title + (f" {version}" if version else "")
    name += f" ({date})({pub})"
    if machine:
        name += f"({machine})"
    for lg in langs:
        name += f"({lg})"
    name += extra
    return _safe_filename(name) + ext.lower()


# ---------------------------------------------------------------------------
# Claude (opcional)
# ---------------------------------------------------------------------------
def ask_claude(cfg: Dict[str, Any], system: str, prompt: str, max_tokens: int = 700) -> Optional[Dict[str, Any]]:
    key = (cfg.get("anthropic_api_key") or "").strip()
    if not key or not cfg.get("ia_activa", True):
        return None
    body = json.dumps({
        "model": cfg.get("anthropic_modelo") or "claude-haiku-5-5",
        "max_tokens": max_tokens,
        "system": system,
        "messages": [{"role": "user", "content": prompt}],
    }).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    with urllib.request.urlopen(req, timeout=90) as r:
        data = json.loads(r.read().decode())
    txt = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
    m = re.search(r"\{.*\}", txt, re.S)
    return json.loads(m.group(0)) if m else None


# Carpetas que no se ofrecen a la IA (las decides tú o salen solas por año/autor)
SKIP_IA_PREFIXES = ("00 ", "01 ", "02 ", "03 HOMEBREW/SELECCION HOMEBREW", "04 COLECCIONES DISCO",
                    "05 SELECCIONES/_SUPER SELECTION", "05 SELECCIONES/_RGS", "07 REVISTAS", "08 TOPS", "09 MISC",
                    "10 APPS ZX", "11 DEMOSCENE", "12 MAPAS")

_IA_SYSTEM = (
    "Eres el bibliotecario de una colección TOSEC de ZX Spectrum. Recibes los datos de un juego "
    "publicado en itch.io y respondes SOLO con un objeto JSON, sin texto alrededor."
)


# ---------------------------------------------------------------------------
# Motor
# ---------------------------------------------------------------------------
class Novedades:
    """ctx: dict con
        data_dir, temp_path, logs_dir
        scanner          -> DirectoryScanner (destinos normales)
        get_index()      -> SmartIndex listo o None (destinos aprendidos)
        get_catalog()    -> finder.Catalog listo o None (¿ya lo tengo? / grafía de editores)
        final_dir(row)   -> comprobación en disco de la ruta (rangos...) [opcional]
    """

    def __init__(self, ctx: Dict[str, Any], log: Optional[Callable[[str], None]] = None):
        self.ctx = ctx
        self.log_lines: List[str] = []
        self._ext_log = log
        self.cfg = self.load_cfg()
        self.web = Web(pause=float(self.cfg.get("pausa_segundos", 1.5)), log=self.log)
        if self.cfg.get("itch_cookie"):
            self.web.set_cookie(self.cfg["itch_cookie"])
        self._pub_names: Optional[Dict[str, str]] = None

    # ----- rutas y estado -----
    def path(self, name: str) -> str:
        return os.path.join(self.ctx["data_dir"], name)

    def load_cfg(self) -> Dict[str, Any]:
        cfg = json.loads(json.dumps(DEFAULT_CFG))
        user = _read_json(os.path.join(self.ctx["data_dir"], "novedades.json"), {})
        cfg.update({k: v for k, v in user.items() if k in DEFAULT_CFG})
        return cfg

    def save_cfg(self, new: Dict[str, Any]) -> None:
        cur = _read_json(self.path("novedades.json"), {})
        for k, v in new.items():
            if k in DEFAULT_CFG:
                cur[k] = v
        _write_json(self.path("novedades.json"), cur)
        self.cfg = self.load_cfg()

    def load_state(self) -> Dict[str, Any]:
        st = _read_json(self.path("novedades_estado.json"), {})
        st.setdefault("games", {})
        st.setdefault("pages", {})
        st.setdefault("runs", 0)
        if not st.get("arreglo_fechas_v1"):
            # Hasta el 29/11/2026 las fechas de itch.io en español se leían mal (1 de enero) y
            # algunos juegos nuevos quedaron apuntados como "ya conocidos": se vuelven a mirar.
            bad = [u for u, g in st["games"].items()
                   if g.get("estado") in ("base", "revisar_luego", "sin_spectrum", "error")
                   and (not g.get("fecha") or str(g.get("fecha")).endswith("-01-01"))]
            for u in bad:
                st["games"].pop(u, None)
            st["arreglo_fechas_v1"] = len(bad) or True
        return st

    def save_state(self, st: Dict[str, Any]) -> None:
        _write_json(self.path("novedades_estado.json"), st)

    def log(self, s: str) -> None:
        line = f"{_dt.datetime.now():%H:%M:%S} {s}"
        self.log_lines.append(line)
        if self._ext_log:
            self._ext_log(line)

    # ----- 1. fuentes -----
    def parse_sources(self) -> List[Dict[str, str]]:
        out = []
        for line in self.cfg.get("fuentes") or []:
            line = (line or "").strip()
            if not line or line.startswith("#"):
                continue
            parts = [x.strip() for x in line.split("|")]
            src = {"url": parts[0], "seguir": ""}
            for p in parts[1:]:
                low = p.lower()
                if low.startswith("seguir:"):
                    src["seguir"] = p.split(":", 1)[1].strip()
                elif low in ("directo", "descargas directas"):
                    src["directo"] = True
                elif ":" in p:
                    k, v = p.split(":", 1)
                    k = k.strip().lower()
                    if k in ("editor", "idiomas", "mod"):
                        src[k] = v.strip()
            out.append(src)
        return out

    def collect(self, src: Dict[str, str], st: Dict[str, Any]) -> List[Dict[str, Any]]:
        url = src["url"]
        g = normalize_game_url(url)
        if g and urllib.parse.urlparse(url).path.strip("/").count("/") == 0 and not url.endswith(".xml"):
            return [{"url": g}]
        body = self.web.text(url)
        head = body.lstrip()[:300].lower()
        found: List[Dict[str, Any]] = []
        if not (head.startswith("<?xml") or "<rss" in head or "<feed" in head) and not src.get("seguir"):
            # ¿La web publica un feed (Blogger, WordPress...)? Entonces se lee el feed, que trae
            # los artículos completos con su fecha.
            m = re.search(r'<link[^>]+type=["\']application/(?:atom|rss)\+xml["\'][^>]*>', body, re.I)
            hm = re.search(r'href=["\']([^"\']+)', m.group(0)) if m else None
            if hm:
                feed_url = urllib.parse.urljoin(url, _html.unescape(hm.group(1)))
                if "/feeds/posts/" in feed_url and "max-results" not in feed_url:
                    feed_url += ("&" if "?" in feed_url else "?") + "max-results=50"
                self.log(f"   uso su feed: {feed_url}")
                body = self.web.text(feed_url)
                head = body.lstrip()[:300].lower()
        if head.startswith("<?xml") or "<rss" in head or "<feed" in head:
            found = self._from_feed(body)
        else:
            found = self._links_in_html(body)
            pat = src.get("seguir")
            if pat:
                base = urllib.parse.urlparse(url)
                arts = []
                for href in re.findall(r'href=["\']([^"\'#]+)', body):
                    full = urllib.parse.urljoin(url, _html.unescape(href))
                    pu = urllib.parse.urlparse(full)
                    if pu.netloc == base.netloc and pat.lower() in full.lower() and full not in arts and full != url:
                        arts.append(full)
                new_arts = [a for a in arts if a not in st["pages"]][:15]
                for a in new_arts:
                    try:
                        found += self._links_in_html(self.web.text(a))
                        st["pages"][a] = _now()
                    except Exception as e:
                        self.log(f"   no pude leer {a}: {e}")
        seen, out = set(), []
        for f in found:
            if f["url"] not in seen:
                seen.add(f["url"])
                out.append(f)
        return out

    _WALL_KEEP = re.compile(r"updat|actualiz|new version|nueva versi|upload|subi|publish|public|releas|lanz|devlog|"
                            r"patch|parche|\bv\d+(\.\d+)+|fix", re.I)
    _WALL_SKIP = re.compile(r"\brated\b|valor|added .* to (a|the|their) collection|a[ñn]adi\w* .* colecci|"
                            r"\bfollow|\bsigue|comment", re.I)

    @staticmethod
    def _age_days(text: str) -> Optional[float]:
        """'14 minutes ago', '2 hours ago', '1 day ago', 'hace 3 días'... -> días."""
        m = re.search(r"(\d+|an?|un|una)\s+(minute|minuto|hour|hora|day|d[ií]a|week|semana|month|mes|year|a[ñn]o)", text, re.I)
        if not m:
            return None
        n = 1 if not m.group(1).isdigit() else int(m.group(1))
        u = m.group(2).lower()
        mult = {"min": 1 / 1440, "hou": 1 / 24, "hor": 1 / 24, "day": 1, "dia": 1, "día": 1, "wee": 7, "sem": 7,
                "mon": 30, "mes": 30, "yea": 365, "año": 365, "ano": 365}
        for k, v in mult.items():
            if u.startswith(k):
                return n * v
        return None

    def collect_wall(self, since_days: Optional[float] = None, max_pages: int = 12) -> List[Dict[str, Any]]:
        """Juegos que aparecen en tu muro con novedades (versión nueva, archivo subido, devlog...).
        Recorre las páginas del muro ("Página siguiente") hasta llegar a lo ya revisado."""
        out: List[Dict[str, Any]] = []
        if since_days is None:
            since_days = 3.0
        for wurl in self.cfg.get("muro_urls") or []:
            page_url, pages, total = wurl, 0, 0
            while page_url and pages < max_pages:
                pages += 1
                _s, _h, raw, final = self.web.request(page_url)
                if "/login" in final:
                    raise RuntimeError("itch.io pide iniciar sesión: copia otra vez la cookie del navegador (ha caducado)")
                text = raw.decode("utf-8", "replace")
                if pages == 1:
                    self.debug_dump("muro__" + wurl, text)     # para poder revisar qué enseña el muro
                if 'class="logged_in' not in text and re.search(r'href="/login"', text) and "event_row" not in text:
                    raise RuntimeError("no parece que la cookie de itch.io sea válida (el muro sale como visitante)")
                # solo la lista de entradas (fuera quedan la columna derecha y el pie)
                body = text
                for marker in ('class="right_column"', 'class="next_page"', 'class="footer"'):
                    k = body.find(marker)
                    if k > 0:
                        body = body[:k]
                chunks = re.split(r'(?=<div[^>]+class="[^"]*\bevent_row\b)', body)[1:]
                total += len(chunks)
                oldest = 0.0
                for ch in chunks:
                    plain = _strip_tags(ch)[:600]
                    age = self._age_days(plain[:200])
                    if age is not None:
                        oldest = max(oldest, age)
                    games = []
                    for m in ITCH_GAME_RE.finditer(ch):
                        g = normalize_game_url(m.group(0))
                        if g and g not in games:
                            games.append(g)
                    short = re.sub(r"\s+", " ", plain)[:110]
                    if age is not None and age > since_days:
                        continue
                    if not self._WALL_KEEP.search(plain) or (self._WALL_SKIP.search(plain[:120]) and not self._WALL_KEEP.search(plain[:120])):
                        self.log(f"     · descartada: {short}")
                        continue
                    self.log(f"     · {short}  ->  {', '.join(games[:3]) or 'sin enlace a juego'}")
                    for g in games[:3]:
                        out.append({"url": g, "muro": True, "evento": re.sub(r"\s+", " ", plain)[:160]})
                nm = re.search(r'class="next_page"[^>]*>\s*<a href="([^"]+)"', text) or re.search(r'href="(\?from_event=\d+)"', text)
                if not chunks or oldest > since_days or not nm:
                    break
                page_url = urllib.parse.urljoin(wurl.split("?")[0], _html.unescape(nm.group(1)))
                if "filter=" in wurl and "filter=" not in page_url:
                    page_url += "&" + wurl.split("?", 1)[1]
            self.log(f"   {wurl}: {total} entradas leídas en {pages} página(s) (hasta {since_days:.1f} días atrás)")
        seen, uniq = set(), []
        for o in out:
            if o["url"] not in seen:
                seen.add(o["url"])
                uniq.append(o)
        return uniq

    def quick_uploads_changed(self, known: Dict[str, Any]) -> Optional[bool]:
        """Con clave API: ¿han cambiado los archivos de un juego ya conocido? (sin leer su página).
        None = no se puede saber así."""
        key = (self.cfg.get("itch_api_key") or "").strip()
        if not key or looks_like_cookie(key) or not known.get("id") or known.get("via") != "api":
            return None
        try:
            d = self.web.json(f"https://api.itch.io/games/{known['id']}/uploads", secret_headers={"Authorization": key})
        except Exception:
            return None
        prev = known.get("uploads") or {}
        for u in d.get("uploads") or []:
            sig = f"{u.get('updated_at') or u.get('created_at') or ''}|{u.get('size') or 0}"
            if prev.get(_ukey(u)) != sig:
                return True
        return False

    # ===== Webs con descargas directas (no itch.io) =====
    _MONTHS = {m: i for i, m in enumerate(["january", "february", "march", "april", "may", "june", "july", "august",
                                           "september", "october", "november", "december"], 1)}
    _MONTHS.update({m: i for i, m in enumerate(["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
                                                "septiembre", "octubre", "noviembre", "diciembre"], 1)})

    def _dates_in(self, text: str) -> List[Tuple[int, str]]:
        out = []
        for m in re.finditer(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:de\s+)?([A-Za-zé]+)\s+(?:de\s+)?((?:19|20)\d\d)\b", text):
            mo = self._MONTHS.get(m.group(2).lower())
            if mo:
                try:
                    out.append((m.start(), _dt.date(int(m.group(3)), mo, int(m.group(1))).isoformat()))
                except ValueError:
                    pass
        return out

    @staticmethod
    def _title_from_file(url: str) -> str:
        stem = os.path.splitext(urllib.parse.unquote(urllib.parse.urlparse(url).path.rsplit("/", 1)[-1]))[0]
        t = re.sub(r"[_]+", " ", stem)
        if "-" in t and " " not in t:
            t = t.replace("-", " ")
        t = re.sub(r"\s+(zx\s*)?(spectrum|speccy)(\s*(48|128|48k|128k|plus3|\+3))?\b.*$", "", t, flags=re.I)
        t = re.sub(r"\s+(all versions?|todas las versiones|final|release)$", "", t, flags=re.I).strip()
        if t.islower():
            t = " ".join(w.capitalize() if w not in ("of", "the", "and", "de", "la", "el", "in", "on") or i == 0 else w
                         for i, w in enumerate(t.split()))
        return t

    def collect_direct(self, src: Dict[str, str]) -> List[Dict[str, Any]]:
        """Enlaces a archivos (.tap, .zip...) en una web que no usa itch.io."""
        url = src["url"]
        page_url, frag = (url.split("#", 1) + [""])[:2]
        html_text = self.web.text(page_url)
        if frag:   # solo la sección pedida (p. ej. #sinclair-zx-spectrum-128k)
            m = re.search(r'id=["\']' + re.escape(frag) + r'["\']', html_text)
            if m:
                rest = html_text[m.end():]
                tag = re.search(r"<(h[1-6]|section)[^>]*id=", rest)
                html_text = html_text[m.start(): m.end() + (tag.start() if tag else len(rest))]
        dates = self._dates_in(html_text)
        out, prev_end, seen = [], 0, set()
        for m in re.finditer(r'href=["\']([^"\'#]+)["\']', html_text):
            href = urllib.parse.urljoin(page_url, _html.unescape(m.group(1)))
            ext = os.path.splitext(urllib.parse.urlparse(href).path)[1].lower()
            if ext not in SPECTRUM_FILES and ext not in ARCHIVES:
                continue
            if href in seen:
                continue
            seen.add(href)
            ctx = _strip_tags(html_text[max(prev_end, m.start() - 1500): m.end() + 60])[-1200:]
            prev_end = m.end()
            if ext not in UNAMBIGUOUS:
                if OTHER_SYSTEMS.search(ctx + " " + href) and not SPECTRUM_TEXT.search(ctx + " " + href):
                    continue
                if not SPECTRUM_TEXT.search(ctx + " " + href + " " + (frag or "")) and not src.get("solo_spectrum"):
                    continue
            if next_only(ctx[-400:] + " " + href):
                continue
            date = None
            mu = re.search(r"(20\d\d)(\d\d)(\d\d)", href) or re.search(r"/(20\d\d)/(\d\d)/", href)
            if mu:
                try:
                    date = _dt.date(int(mu.group(1)), int(mu.group(2)), int(mu.group(3)) if mu.lastindex >= 3 else 1).isoformat()
                except ValueError:
                    date = None
            if not date:
                before = [d for pos, d in dates if pos < m.start()]
                date = before[-1] if before else None
            out.append({"url": href, "direct": True, "page": url, "title": self._title_from_file(href),
                        "date": date, "context": ctx[-800:] + " " + (frag or "")})
        return out

    def _head_sig(self, url: str) -> Optional[str]:
        try:
            req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
            self.web._wait(url)
            with self.web.opener.open(req, timeout=30) as r:
                lm, cl, et = r.headers.get("Last-Modified"), r.headers.get("Content-Length"), r.headers.get("ETag")
            if not (lm or cl or et):
                return None
            return f"{lm}|{cl}|{et}"
        except Exception:
            return None

    def find_original(self, title: str) -> Optional[Dict[str, Any]]:
        """Para los MOD: año y editor del juego original según tu colección."""
        cat = (self.ctx.get("get_catalog") or (lambda: None))()
        if cat is None:
            return None
        words = sd.sort_key(title).split()
        suffix = {"80", "CE", "SE", "DX", "ARCADE", "COMPLETE", "EDITION", "DELUXE", "PLUS", "REMIX", "ZX", "128",
                  "48", "ENHANCED", "REDUX", "FIX", "EXTENDED", "SPECIAL", "ALPHA", "BETA", "FINAL"}
        cands = []
        for n in range(len(words), 0, -1):
            key = " ".join(words[:n])
            if n < len(words) and not all(w in suffix or w.isdigit() for w in words[n:]):
                if " - " not in title:
                    continue
            want = sd.nz(key)
            for r in getattr(cat, "_rows", []):
                if sd.nz(r.get("title") or "") == want and r.get("date") and r.get("pubs"):
                    y = re.match(r"(19\d\d)", r["date"] or "")
                    if y:
                        cands.append((int(y.group(1)), r["pubs"][0], r.get("name")))
            if cands:
                break
            if " - " in title and n == len(words):
                base = sd.sort_key(title.split(" - ")[0]).split()
                if base and base != words:
                    words = base
        if not cands:
            return None
        cands.sort()
        y, pub, name = cands[0]
        return {"year": y, "pub": pub, "ejemplo": name}

    def process_direct(self, items: List[Dict[str, Any]], st: Dict[str, Any], report: Dict[str, Any],
                       al_dia: str, simulate: bool, temp: str, cache: str, say) -> None:
        dst = st.setdefault("directos", {})
        by_page: Dict[str, List[Dict[str, Any]]] = {}
        for it in items:
            by_page.setdefault(it["page"], []).append(it)
        for page, its in by_page.items():
            opts = next((o for o in self.parse_sources() if o["url"] == page), {})
            first_scan = not st["pages"].get("init:" + page)
            for it in its:
                url = it["url"]
                k = dst.get(url)
                new_date = bool(it.get("date") and it["date"] > al_dia)
                if k is None and first_scan and not new_date:
                    dst[url] = {"sig": None, "estado": "base", "fecha": it.get("date"), "titulo": it["title"]}
                    report["base"] += 1
                    continue
                update = False
                if k is not None:
                    sig = self._head_sig(url)
                    if k.get("sig") is None or sig is None:
                        k["sig"] = sig or k.get("sig")
                        continue
                    if sig == k["sig"]:
                        continue
                    update = True
                    k["sig"] = sig
                say(f"Descarga directa: {it['title']}")
                self.log(f"Directo: {url}")
                game = {"url": page, "title": it["title"], "authors": [opts.get("editor")] if opts.get("editor") else [],
                        "date": it.get("date"), "year": int((it.get("date") or str(_dt.date.today().year))[:4]),
                        "languages_text": "", "tags_text": "", "description": it.get("context", ""),
                        "_langs": [x.strip().upper() for x in (opts.get("idiomas") or "").split(",") if x.strip()],
                        "_machine_by_ext": {".dsk": "+3", ".trd": "Pentagon", ".scl": "Pentagon"}}
                entry: Dict[str, Any] = {"url": url, "titulo": it["title"], "autores": game["authors"] or ["?"],
                                         "fecha": it.get("date"), "precio": "descarga directa", "idiomas_web": opts.get("idiomas", ""),
                                         "etiquetas": "", "archivos": [], "avisos": [], "post": page.split("#")[0], "post_url": page}
                if update:
                    entry["actualizacion"] = True
                if opts.get("mod"):
                    orig = self.find_original(it["title"])
                    yy = str(game["year"])[-2:]
                    game["_flags"] = f"[{opts['mod']}'{yy}][MOD]"
                    if orig:
                        game["_orig"] = orig
                        entry["autores"] = [orig["pub"], opts["mod"]]
                    else:
                        game["authors"] = [opts["mod"]]
                        entry["avisos"].append("no encuentro el juego original en tu colección: pon tú el año y el editor originales")
                if not game["authors"] and not game.get("_orig"):
                    game["authors"] = [urllib.parse.urlparse(page).netloc.replace("www.", "")]
                    entry["avisos"].append("editor desconocido: pon '| editor: Nombre' en la fuente")
                if simulate:
                    files = [{"orig": os.path.basename(urllib.parse.unquote(urllib.parse.urlparse(url).path)), "src": None}]
                    extras = []
                else:
                    gdir = os.path.join(cache, "_directo", _safe_filename(urllib.parse.urlparse(page).netloc),
                                        _safe_filename(it["title"])[:80])
                    try:
                        fn = _safe_filename(os.path.basename(urllib.parse.unquote(urllib.parse.urlparse(url).path)))
                        p = self.web.download(url, gdir, fn, int(float(self.cfg.get("max_mb_por_archivo", 80)) * (1 << 20)))
                    except Exception as e:
                        report["errores"].append(f"{url}: {e}")
                        dst[url] = dict(k or {}, estado="error", fecha=it.get("date"), titulo=it["title"])
                        continue
                    xdir = os.path.join(gdir, "_extraido")
                    os.makedirs(xdir, exist_ok=True)
                    spec, extras = self._spectrum_files_from(p, xdir)
                    files = []
                    for x in spec:
                        bn = os.path.basename(x)
                        if os.path.splitext(bn)[1].lower() not in UNAMBIGUOUS and OTHER_SYSTEMS.search(bn.replace("_", " ")):
                            continue
                        if NEXT_TEXT.search(bn.replace("_", " ")) or os.path.splitext(bn)[1].lower() in NEXT_FILES:
                            continue
                        files.append({"orig": bn, "src": x})
                    if not files:
                        dst[url] = {"sig": self._head_sig(url), "estado": "sin_spectrum", "fecha": it.get("date"), "titulo": it["title"]}
                        report["omitidos"].append({"url": url, "titulo": it["title"], "motivo": "no lleva archivos de Spectrum"})
                        continue
                game["_files"] = files
                self._finish(entry, game, files, extras, simulate, report, temp)
                if not simulate:
                    dst[url] = {"sig": (k or {}).get("sig") or self._head_sig(url), "estado": "descargado",
                                "fecha": it.get("date"), "titulo": it["title"]}
            if not simulate:
                st["pages"]["init:" + page] = _now()

    def _from_feed(self, xml_text: str) -> List[Dict[str, Any]]:
        import xml.etree.ElementTree as ET
        out = []
        try:
            root = ET.fromstring(xml_text.encode("utf-8", "replace"))
        except ET.ParseError:
            return self._links_in_html(xml_text)
        for it in root.iter():
            tag = it.tag.split("}")[-1]
            if tag not in ("item", "entry"):
                continue
            fields: Dict[str, str] = {}
            link = ""
            for c in it:
                t = c.tag.split("}")[-1]
                if t == "link":
                    href = c.get("href") or (c.text or "")
                    if not link or c.get("rel") in (None, "alternate"):
                        if c.get("rel") in (None, "alternate"):
                            link = href.strip()
                    continue
                if t not in fields or t in ("content", "encoded"):
                    fields[t] = c.text or ""
            g = normalize_game_url(link)
            date = None
            for k in ("pubDate", "createDate", "published", "updated"):
                if fields.get(k):
                    try:
                        date = email.utils.parsedate_to_datetime(fields[k]).date()
                    except Exception:
                        date = _parse_itch_date(fields[k])
                    if date:
                        break
            title = _strip_tags(fields.get("plainTitle") or fields.get("title") or "")
            if g:
                out.append({"url": g, "title": title, "date": date.isoformat() if date else None,
                            "price": fields.get("price")})
                continue
            # Entrada de un blog (Blogger, WordPress...): los juegos son los enlaces a itch.io del artículo
            body = " ".join(fields.get(k, "") for k in ("content", "encoded", "description", "summary"))
            if not SPECTRUM_TEXT.search(title + " " + _strip_tags(body)[:4000]):
                continue      # artículo de otro sistema (Amstrad, MSX, PC...)
            if next_only(title):
                continue      # juego de ZX Spectrum Next
            for x in self._links_in_html(body):
                x.update(date=date.isoformat() if date else None, post=title[:120], post_url=link)
                out.append(x)
        return out

    def _links_in_html(self, text: str) -> List[Dict[str, Any]]:
        out = []
        for m in ITCH_GAME_RE.finditer(text):
            g = normalize_game_url(m.group(0))
            if g:
                out.append({"url": g})
        return out

    # ----- 2. datos del juego -----
    def fetch_game(self, url: str) -> Dict[str, Any]:
        data = {}
        try:
            data = self.web.json(url + "/data.json")
        except Exception as e:
            self.log(f"   sin data.json ({e})")
        page_html = self.web.text(url)
        page = parse_game_page(page_html)
        info = page["info"]
        authors = []
        a = info.get("author") or info.get("authors")
        if a and a.get("text"):      # nombre visible en la ficha ("Quatro Games", no "quatrogames")
            authors = [x.strip() for x in re.split(r",\s*", a["text"]) if x.strip()]
        if not authors:
            authors = [a.get("name") for a in (data.get("authors") or []) if a.get("name")]
        if not authors:
            authors = [urllib.parse.urlparse(url).netloc.split(".")[0]]
        def _date_of(keys):
            for k in keys:
                if k in info:
                    for t in (info[k].get("titles") or []) + [info[k].get("text", "")]:
                        d = _parse_itch_date(t)
                        if d:
                            return d
            return None
        date = _date_of(("release date", "published")) or _date_of(("updated",))
        updated = _date_of(("updated",)) or date
        langs_txt = (info.get("languages") or {}).get("text", "")
        tags_txt = ", ".join(filter(None, [(info.get(k) or {}).get("text", "") for k in ("tags", "genre", "made with", "ai disclosure")]))
        price = (data.get("price") or "").strip()
        price_val = 0.0
        m = re.search(r"(\d+(?:[.,]\d+)?)", price)
        if m:
            price_val = float(m.group(1).replace(",", "."))
        nyop = bool(re.search(r"name your own price|pon tu precio", page["buy_text"] + " " + page["description"][:0], re.I))
        return {
            "url": url, "id": data.get("id"), "title": data.get("title") or page["title"],
            "authors": authors, "date": date.isoformat() if date else None,
            "year": date.year if date else None, "languages_text": langs_txt, "tags_text": tags_txt,
            "updated": updated.isoformat() if updated else None,
            "platforms": (info.get("platforms") or {}).get("text", ""),
            "description": page["description"][:6000], "price": price, "price_value": price_val,
            "nyop": nyop, "csrf": page["csrf"], "page_uploads": page["uploads"],
            "status": (info.get("status") or {}).get("text", ""),
            "_html": page_html,
        }

    # ----- 3. descarga -----
    def list_uploads(self, game: Dict[str, Any]) -> List[Dict[str, Any]]:
        key = (self.cfg.get("itch_api_key") or "").strip()
        if looks_like_cookie(key):
            key = ""
        if key and game.get("id"):
            try:
                d = self.web.json(f"https://api.itch.io/games/{game['id']}/uploads",
                                  secret_headers={"Authorization": key})   # API v2: la clave tal cual
                ups = []
                for u in d.get("uploads") or []:
                    plats = [p for p in ("windows", "linux", "osx", "android") if u.get(f"p_{p}") or p in (u.get("traits") or [])]
                    ups.append({"id": _ukey(u), "filename": u.get("filename") or u.get("display_name") or "",
                                "size": u.get("size") or 0, "platforms": plats,
                                "updated": u.get("updated_at") or u.get("created_at") or "", "via": "api"})
                return ups
            except Exception as e:
                self.log(f"   la API v2 de itch.io no dio la lista de archivos ({e}); pruebo la v1")
                try:
                    d = self.web.json(f"https://itch.io/api/1/{key}/game/{game['id']}/uploads",
                                      secret_headers={"Authorization": f"Bearer {key}"})
                    return [{"id": _ukey(u), "filename": u.get("filename") or "", "size": u.get("size") or 0,
                             "platforms": [p for p in ("windows", "linux", "osx", "android") if u.get(f"p_{p}")],
                             "updated": u.get("updated_at") or u.get("created_at") or "", "via": "api1"}
                            for u in d.get("uploads") or []]
                except Exception as e2:
                    self.log(f"   tampoco la v1 ({e2}); pruebo con la página")
        return [{"id": u.get("id"), "filename": u.get("filename") or "", "size": u.get("size") or "",
                 "platforms": u.get("platforms") or [], "updated": "", "via": "web"} for u in game.get("page_uploads") or []]

    def download_upload(self, game: Dict[str, Any], up: Dict[str, Any], dest_dir: str) -> str:
        max_bytes = int(float(self.cfg.get("max_mb_por_archivo", 80)) * (1 << 20))
        fn = _safe_filename(up.get("filename") or f"upload_{up['id']}")
        key = (self.cfg.get("itch_api_key") or "").strip()
        if looks_like_cookie(key):
            key = ""
        if key and up.get("id"):
            try:
                return self.web.download(f"https://api.itch.io/uploads/{up['id']}/download", dest_dir, fn, max_bytes,
                                         secret_headers={"Authorization": key})
            except ValueError:
                raise
            except Exception as e:
                self.log(f"   descarga por API v2 fallida ({e}); pruebo la API v1")
            try:
                d = self.web.json(f"https://itch.io/api/1/{key}/upload/{up['id']}/download",
                                  secret_headers={"Authorization": f"Bearer {key}"})
                if d.get("url"):
                    return self.web.download(d["url"], dest_dir, fn, max_bytes)
            except ValueError:
                raise
            except Exception as e:
                self.log(f"   descarga por API v1 fallida ({e}); pruebo como el navegador")
        return self._download_web(game, up, dest_dir, fn, max_bytes)

    def _download_web(self, game, up, dest_dir, fn, max_bytes) -> str:
        """Camino del navegador. Juegos gratis: botón Download -> /file/<id>.
        'Pon tu precio': 'No, gracias, llévame a las descargas' -> /download_url -> página de descarga."""
        url = game["url"]
        csrf = game.get("csrf") or ""
        if up.get("id"):
            try:
                raw = self.web.text(f"{url}/file/{up['id']}?source=view_game&as_props=1&after_download_lightbox=true",
                                    data={"csrf_token": csrf}, headers={"Referer": url, "X-Requested-With": "XMLHttpRequest"})
                d = json.loads(raw)
                if d.get("url"):
                    return self.web.download(d["url"], dest_dir, fn, max_bytes)
                self.debug_dump(url + "__respuesta_ficha_" + str(up["id"]), raw[:2000])
            except Exception as e:
                self.log(f"   descarga directa no disponible ({e}); pruebo la página de descargas")
        # "Pon tu precio" (o botones que no se ven en la ficha): página de descargas
        d = json.loads(self.web.text(f"{url}/download_url", data={"csrf_token": csrf},
                                     headers={"Referer": url + "/purchase", "X-Requested-With": "XMLHttpRequest"}))
        dl_page_url = d.get("url")
        if not dl_page_url:
            raise RuntimeError("itch.io no da enlace de descarga (¿de pago?)")
        dl_html = self.web.text(dl_page_url)
        page = parse_game_page(dl_html)
        dkey = dl_page_url.rstrip("/").split("/")[-1]
        target = None
        for u in page["uploads"]:
            if _ukey(u) == str(up.get("id")) or (u.get("filename") and u.get("filename") == up.get("filename")):
                target = u
                break
        if not target or not target.get("id"):
            self.debug_dump(game["url"] + "__descargas", dl_html)
            raise RuntimeError("no está en la descarga gratuita (probablemente solo pagando)")
        tok = page.get("csrf") or csrf
        answers = []
        for q, body in ((f"key={dkey}&source=game_download", {"csrf_token": tok}),
                        (f"source=game_download&key={dkey}&as_props=1&after_download_lightbox=true", {"csrf_token": tok}),
                        ("source=game_download", {"csrf_token": tok, "key": dkey})):
            try:
                raw = self.web.text(f"{url}/file/{target['id']}?{q}", data=body,
                                    headers={"Referer": dl_page_url, "X-Requested-With": "XMLHttpRequest",
                                             "Accept": "application/json, text/javascript, */*; q=0.01"})
            except Exception as e:
                answers.append(f"{q} -> {e}")
                continue
            answers.append(f"{q} -> {raw[:300]}")
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            link = d.get("url") or d.get("download_url") or (d.get("upload") or {}).get("url")
            if link:
                return self.web.download(link, dest_dir, fn, max_bytes)
        self.debug_dump(game["url"] + "__respuesta_" + str(target["id"]), "\n\n".join(answers))
        raise RuntimeError("itch.io no da el enlace del archivo (con la clave API de itch.io se evita este camino)")

    def debug_dump(self, url: str, html_text: str) -> None:
        """Guarda la página tal cual en registros\novedades_debug para poder ajustar el lector."""
        d = self.ctx.get("logs_dir")
        if not d:
            return
        try:
            d = os.path.join(d, "novedades_debug")
            os.makedirs(d, exist_ok=True)
            name = _safe_filename(re.sub(r"^https?://", "", url).replace("/", "__"))[:150] + ".html"
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(html_text)
        except Exception:
            pass

    # ----- 4. nombres TOSEC -----
    def canonical_publisher(self, name: str) -> str:
        """Usa la grafía que ya tienes en tu colección ('quatrogames' -> 'Quatro Games')."""
        if self._pub_names is None:
            self._pub_names = {}
            cat = (self.ctx.get("get_catalog") or (lambda: None))()
            if cat is not None:
                cnt: Dict[str, Dict[str, int]] = {}
                for r in getattr(cat, "_rows", []):
                    for p in r.get("pubs") or []:
                        k = sd.nz(p)
                        if k:
                            cnt.setdefault(k, {}).setdefault(p, 0)
                            cnt[k][p] += 1
                self._pub_names = {k: max(v.items(), key=lambda kv: kv[1])[0] for k, v in cnt.items()}
        for v in sd.name_variants(name):
            if v in self._pub_names:
                return self._pub_names[v]
        return name.strip()

    def map_langs(self, text: str) -> List[str]:
        out = []
        table = {k.lower(): v for k, v in (self.cfg.get("idiomas") or {}).items()}
        for part in re.split(r",|/|;|\band\b", (text or "").lower()):
            p = part.strip()
            if not p:
                continue
            if p in table:
                out.append(table[p])
                continue
            for k, v in table.items():
                if p.startswith(k):
                    out.append(v)
                    break
        return out

    def names_for(self, game: Dict[str, Any], files: List[Dict[str, Any]], ia: Optional[Dict[str, Any]]) -> None:
        """Rellena f['tosec'] y f['dudas'] para cada archivo de Spectrum."""
        title, version = tosec_title(game["title"])
        if ia and ia.get("titulo"):
            t2, v2 = tosec_title(ia["titulo"])
            title, version = t2 or title, version or v2
        pubs = [self.canonical_publisher(a) for a in game["authors"]]
        if game.get("_orig"):                       # MOD de un juego que ya tienes
            pubs = [game["_orig"]["pub"]]
        if ia and ia.get("editor") and not any(sd.nz(ia["editor"]) == sd.nz(p) for p in pubs):
            pass   # nos quedamos con los autores de itch.io; la IA solo opina si no hay
        year = game.get("year") or (ia or {}).get("anio")
        if game.get("_orig") and year:
            year = f"{game['_orig']['year']}-{year}" if str(game["_orig"]["year"]) != str(year) else year
        text_all = " ".join([game["title"], game.get("tags_text", ""), game.get("description", "")[:3000]])
        game_machine = _machine_from_text(text_all) or (ia or {}).get("maquina")
        game_langs = (game.get("_langs") or self.map_langs(game.get("languages_text", ""))
                      or [x.upper() for x in (ia or {}).get("idiomas") or []])
        order = self.cfg.get("orden_idiomas") or ["ES", "EN"]
        used: Dict[str, int] = {}
        for f in files:
            dudas = []
            fn = f["orig"]
            ext = os.path.splitext(fn)[1].lower()
            m_file = _machine_from_filename(fn)
            machine = m_file or (game.get("_machine_by_ext") or {".dsk": "+3"}).get(ext) or game_machine
            if ext in (".dsk",) and not machine and re.search(r"\+3", text_all):
                machine = "+3"
            l_file = _langs_from_filename(fn)
            if game_langs and l_file:
                langs = [x for x in l_file if x in game_langs] or l_file
            else:
                langs = l_file or game_langs
            langs = langs if game.get("_langs") else order_langs(langs, order)
            v_file = None
            mv = re.search(r"[ _\-]v(\d+(?:[._]\d+)*)(?=[ _\-]|$)", os.path.splitext(fn)[0], re.I)
            if mv:
                v_file = "v" + mv.group(1).replace("_", ".")
            extra = ""
            md = re.search(r"(^|[^a-z])(demo|preview|beta)([^a-z]|$)", fn.lower())
            is_demo = md.group(2) if md else ""
            ms = re.search(r"(?:side|cara|lado)[ _-]?([ab12])\b", fn, re.I)
            stem = os.path.splitext(fn)[0]
            mp = re.search(r"(part|parte|disk|disco|disc|tape|cinta)[ _-]?(\d)(?![0-9])", stem, re.I)
            if ms:
                extra = f"(Side {ms.group(1).upper().replace('1', 'A').replace('2', 'B')})"
            elif mp:
                kind = {"disk": "Disk", "disco": "Disk", "disc": "Disk", "tape": "Tape", "cinta": "Tape"}.get(mp.group(1).lower(), "Part")
                total = sum(1 for g in files if re.search(mp.group(1) + r"[ _-]?\d(?![0-9])", os.path.splitext(g["orig"])[0], re.I)
                            and os.path.splitext(g["orig"])[1].lower() == ext)
                extra = f"({kind} {mp.group(2)} of {total})" if total > 1 else f"({kind} {mp.group(2)})"
            if not machine:
                dudas.append("máquina (48K/128K) sin confirmar")
            if not langs and not game.get("_flags"):
                dudas.append("idioma sin confirmar")
            if ext == ".mgt" and not m_file:
                dudas.append("imagen MGT (+D/DISCiPLE): revisa la máquina")
            if not year:
                dudas.append("año sin confirmar (19xx)")
            t_name = title + (f" ({is_demo})" if is_demo and is_demo not in title.lower() else "")
            name = build_tosec_name(t_name, version or v_file, year, pubs, machine, langs, ext, extra + (game.get("_flags") or ""))
            base, e = os.path.splitext(name)
            n = used.get(name.lower(), 0)
            if n:
                name = f"{base}[a{'' if n == 1 else n}]{e}"
                dudas.append("dos archivos darían el mismo nombre: revisa cuál es cuál")
            used[name.lower()] = n + 1
            f["tosec"] = name
            f["dudas"] = dudas

    # ----- 5. destinos -----
    def _sem_folders(self, idx) -> List[Dict[str, Any]]:
        try:
            return idx.folders()["FE"]
        except Exception:
            return []

    def _resolve_rule_folder(self, idx, carpeta: str) -> Optional[str]:
        want = sd.nz(carpeta)
        best = None
        for it in self._sem_folders(idx):
            p = it["p"]
            if sd.nz(p).endswith(want) and (best is None or len(p) < len(best)):
                best = p
        return best

    def destinations(self, name: str, game: Dict[str, Any], ia_cats: List[Dict[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {"normales": {"FE": [], "TS": []}, "especiales": [], "ya_tienes": [], "sustituye": []}
        ext = os.path.splitext(name)[1].lower()
        sc = self.ctx.get("scanner")
        if sc is not None:
            try:
                info = sc._parse_tosec_filename(name)
                sug = sc._suggest_destination(info, ext, name)
                for coll in ("FE", "TS"):
                    for p in sug.get(coll, []):
                        d = p.rsplit("/", 1)[0]
                        if d.startswith(("00 TOSEC ALL/TIPOS DE ARCHIVO",)):
                            continue
                        out["normales"][coll].append(d)
            except Exception as e:
                self.log(f"   destinos normales: {e}")
        cat = (self.ctx.get("get_catalog") or (lambda: None))()
        if cat is not None:
            hit = cat.lookup(name) if hasattr(cat, "lookup") else None
            if hit:
                out["ya_tienes"].append(hit.get("fe") or hit.get("ts") or "colección")
        idx = (self.ctx.get("get_index") or (lambda: None))()
        if idx is None:
            return out
        seen = set()

        def add(coll, d, reason, conf, origen):
            k = (coll, d)
            if k in seen or not d:
                return
            seen.add(k)
            row = {"collection": coll, "dir": d, "status": "add", "filename": name, "warnings": []}
            fd = self.ctx.get("final_dir")
            if fd:
                try:
                    row = fd(row)
                except Exception:
                    pass
            out["especiales"].append({"collection": coll, "dir": row["dir"], "reason": reason,
                                      "conf": conf, "origen": origen, "warnings": row.get("warnings") or []})

        try:
            res = idx.analyze(name)
            for r in res.get("replacements", []):
                out["sustituye"].append({"collection": r["collection"], "dir": r["dir"], "old": r["old_name"]})
            for a in res.get("additions", []):
                add(a["collection"], a["dir"], a["reason"], a["conf"], "aprendido")
        except Exception as e:
            self.log(f"   destinos aprendidos: {e}")

        def add_sem(sem, reason, conf, origen):
            try:
                r = idx.plan_file(name, "FE", sem)
                add("FE", r.get("dir"), reason, conf, origen)
                ts, _k = idx.ts_equivalent(sem)
                if ts:
                    r2 = idx.plan_file(name, "TS", ts)
                    add("TS", r2.get("dir"), reason, conf, origen)
            except Exception as e:
                self.log(f"   {sem}: {e}")

        text = " ".join([game["title"], game.get("tags_text", ""), game.get("description", "")[:4000],
                         " ".join(f["orig"] for f in game.get("_files", []))])
        for rule in self.cfg.get("reglas") or []:
            try:
                mm = re.search(rule["si"], text, re.I)
                if mm:
                    sem = self._resolve_rule_folder(idx, rule["carpeta"])
                    if sem:
                        a0 = max(0, mm.start() - 30)
                        snippet = re.sub(r"\s+", " ", text[a0: mm.end() + 30]).strip()
                        add_sem(sem, f"regla '{rule['carpeta']}': la ficha dice «…{snippet}…»", 0.8, "regla")
            except re.error:
                continue
        for c in ia_cats or []:
            sem = c.get("carpeta")
            if sem and sem in {it["p"] for it in self._sem_folders(idx)}:
                add_sem(sem, "IA: " + (c.get("motivo") or "")[:120], 0.6, "ia")
        return out

    # ----- IA -----
    def ia_opinion(self, game: Dict[str, Any], files: List[Dict[str, Any]], need_meta: bool, need_cats: bool) -> Optional[Dict[str, Any]]:
        if not (need_meta or need_cats):
            return None
        idx = (self.ctx.get("get_index") or (lambda: None))()
        folders = []
        if idx is not None and need_cats:
            for it in self._sem_folders(idx):
                p = it["p"]
                if p.count("/") > 2 or p.startswith(SKIP_IA_PREFIXES) or "/AUTORES/" in p + "/":
                    continue
                folders.append(p)
            folders = folders[:700]
        prompt = (
            f"Juego: {game['title']}\nAutores: {', '.join(game['authors'])}\nFecha: {game.get('date')}\n"
            f"Idiomas (itch.io): {game.get('languages_text') or '-'}\nEtiquetas: {game.get('tags_text') or '-'}\n"
            f"Archivos: {', '.join(f['orig'] for f in files)}\n\nDescripción:\n{game.get('description', '')[:3500]}\n\n"
        )
        if folders:
            prompt += "Carpetas temáticas existentes (elige solo de esta lista, 0 a 3, únicamente si encajan claramente):\n"
            prompt += "\n".join(folders) + "\n\n"
        prompt += (
            "Responde con este JSON:\n"
            '{"es_spectrum": true/false, "titulo": "título limpio sin plataforma ni versión", '
            '"anio": 2026 o null, "maquina": "48K"|"128K"|"48K-128K"|"16K"|"+3"|null, '
            '"idiomas": ["ES","EN",...] (códigos de 2 letras del texto del juego, no de la web), '
            '"carpetas": [{"carpeta": "ruta exacta de la lista", "motivo": "breve"}]}'
        )
        try:
            return ask_claude(self.cfg, _IA_SYSTEM, prompt)
        except Exception as e:
            self.log(f"   IA no disponible: {e}")
            return None

    # ----- archivos -----
    def _spectrum_files_from(self, path: str, out_dir: str) -> Tuple[List[str], List[str]]:
        """Devuelve (archivos de Spectrum, extras) ya extraídos en out_dir."""
        ext = os.path.splitext(path)[1].lower()
        if ext in SPECTRUM_FILES:
            return [path], []
        if ext not in ARCHIVES:
            return [], []
        spec, extras = [], []
        try:
            with zipfile.ZipFile(path) as z:
                for zi in z.infolist():
                    if zi.is_dir():
                        continue
                    base = os.path.basename(zi.filename)
                    if not base or base.startswith(".") or "__MACOSX" in zi.filename:
                        continue
                    e = os.path.splitext(base)[1].lower()
                    target = os.path.join(out_dir, _safe_filename(base))
                    if e in SPECTRUM_FILES or e in ARCHIVES:
                        with z.open(zi) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        if e in ARCHIVES:
                            s2, x2 = self._spectrum_files_from(target, out_dir)
                            spec += s2
                            extras += x2
                        else:
                            spec.append(target)
                    elif e in (".pdf", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".scr", ".md", ".nfo", ".doc", ".docx", ".html"):
                        with z.open(zi) as src, open(target, "wb") as dst:
                            shutil.copyfileobj(src, dst)
                        extras.append(target)
        except zipfile.BadZipFile:
            self.log(f"   {os.path.basename(path)}: zip dañado")
        return spec, extras

    # ----- revisión completa -----
    def run(self, only_url: Optional[str] = None, simulate: bool = False,
            progress: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
        st = self.load_state()
        started = _now()
        report: Dict[str, Any] = {"id": _dt.datetime.now().strftime("%Y%m%d_%H%M%S"), "inicio": _ts(started),
                                  "simulacion": simulate, "juegos": [], "omitidos": [], "errores": [], "fuentes": []}
        say = progress or (lambda s: None)
        temp = (self.cfg.get("carpeta_destino") or "").strip() or self.ctx["temp_path"]
        cache = self.path("novedades_descargas")
        os.makedirs(cache, exist_ok=True)
        al_dia = (self.cfg.get("al_dia_hasta") or "").strip()
        if not al_dia:
            al_dia = (_dt.date.today() - _dt.timedelta(days=1)).isoformat()
            if not simulate:
                self.save_cfg({"al_dia_hasta": al_dia})
        report["al_dia_hasta"] = al_dia
        report["base"] = 0
        report["actualizados"] = 0

        # 1. candidatos
        cands: List[Dict[str, Any]] = []
        direct_items: List[Dict[str, Any]] = []
        if only_url:
            g = normalize_game_url(only_url)
            if not g:
                raise ValueError("eso no parece la página de un juego de itch.io (https://autor.itch.io/juego)")
            cands = [{"url": g}]
        else:
            for src in self.parse_sources():
                say(f"Leyendo {src['url']}")
                self.log(f"Fuente: {src['url']}")
                try:
                    if src.get("directo"):
                        d_items = self.collect_direct(src)
                        report["fuentes"].append({"url": src["url"], "juegos": len(d_items)})
                        self.log(f"   {len(d_items)} archivos de Spectrum enlazados")
                        direct_items += d_items
                        continue
                    items = self.collect(src, st)
                    report["fuentes"].append({"url": src["url"], "juegos": len(items)})
                    self.log(f"   {len(items)} juegos enlazados")
                    cands += items
                except Exception as e:
                    report["fuentes"].append({"url": src["url"], "error": str(e)})
                    report["errores"].append(f"fuente {src['url']}: {e}")
                    self.log(f"   ERROR: {e}")
            if self.cfg.get("muro_activo") and self.cfg.get("itch_cookie"):
                say("Leyendo tu muro de itch.io")
                self.log("Muro de itch.io")
                try:
                    last = st.get("muro_ultima_lectura")
                    since = (_now() - last) / 86400 + 0.25 if last else \
                        (_dt.date.today() - _dt.date.fromisoformat(al_dia)).days + 0.5
                    items = self.collect_wall(since_days=max(since, 0.5))
                    report["fuentes"].append({"url": "muro de itch.io", "juegos": len(items)})
                    self.log(f"   {len(items)} juegos con novedades en el muro")
                    cands += items
                except Exception as e:
                    report["fuentes"].append({"url": "muro de itch.io", "error": str(e)})
                    report["errores"].append(f"muro: {e}")
                    self.log(f"   ERROR: {e}")
        uniq: Dict[str, Dict[str, Any]] = {}
        for c in cands:
            uniq.setdefault(c["url"], {}).update({k: v for k, v in c.items() if v})
        todo = []
        for url, c in uniq.items():
            known = st["games"].get(url)
            if only_url:
                todo.append(c)
            elif not known:
                if not c.get("muro") and c.get("date") and c["date"] <= al_dia:
                    st["games"][url] = {"primera_vez": _ts(), "estado": "base", "fecha": c["date"],
                                        "titulo": c.get("title") or c.get("post") or ""}
                    report["base"] += 1     # anunciado hasta la fecha "al día": ni se abre
                    report.setdefault("base_lista", []).append({"url": url, "titulo": c.get("title") or c.get("post") or url,
                                                                "fecha": c["date"]})
                    continue
                todo.append(c)
            elif known.get("estado") in ("revisar_luego", "error") and known.get("intentos", 0) < 5:
                todo.append(c)
            elif known.get("uploads") and not _legit_ref(known, al_dia):
                todo.append(c)   # apunte de una revisión con fallos: se vuelve a mirar
            elif (known.get("estado") == "sin_spectrum" and not known.get("uploads")
                  and (known.get("fecha") or "") > al_dia and known.get("intentos", 0) < 5):
                known["intentos"] = known.get("intentos", 0) + 1
                todo.append(c)   # versión anterior: una descarga fallida quedaba como "sin Spectrum"
            elif known.get("estado") in ("descargado", "base", "sin_spectrum") and c.get("date") and c["date"] > (known.get("fecha") or ""):
                todo.append(c)   # el feed dice que se actualizó
            elif c.get("muro") and known.get("estado") in ("descargado", "base", "sin_spectrum", "antiguo"):
                ch = self.quick_uploads_changed(known)
                if ch is False:
                    continue      # sin cambios: ni se lee la ficha
                c["recheck"] = True
                todo.append(c)
        max_n = int(self.cfg.get("max_juegos_por_vuelta", 40))
        if len(todo) > max_n:
            self.log(f"Hay {len(todo)} juegos nuevos: hoy reviso {max_n}, el resto en la próxima vuelta")
            todo = todo[:max_n]

        # 2..5 por juego
        for n, c in enumerate(todo, 1):
            url = c["url"]
            say(f"[{n}/{len(todo)}] {url}")
            self.log(f"Juego {n}/{len(todo)}: {url}")
            is_new = url not in st["games"]
            known = st["games"].setdefault(url, {"primera_vez": _ts()})
            known["visto"] = _ts()
            try:
                game = self.fetch_game(url)
            except Exception as e:
                known.update(estado="error", intentos=known.get("intentos", 0) + 1, error=str(e))
                report["errores"].append(f"{url}: {e}")
                self.log(f"   ERROR leyendo la ficha: {e}")
                continue
            entry: Dict[str, Any] = {"url": url, "titulo": game["title"], "autores": game["authors"],
                                     "fecha": game["date"],
                                     "precio": game["price"] if game["price_value"] > 0 else ("pon tu precio" if game["nyop"] else "gratis"),
                                     "idiomas_web": game["languages_text"], "etiquetas": game["tags_text"],
                                     "archivos": [], "avisos": []}
            if not game.get("date") and c.get("date"):
                game["date"] = c["date"]
                game["year"] = int(c["date"][:4])
            gdate = game.get("date") or c.get("date")
            known["id"] = game.get("id") or known.get("id")
            # ¿Ya lo tienes? Lo publicado o actualizado hasta la fecha "al día" se apunta sin descargar.
            ref = game.get("updated") if c.get("muro") else gdate
            ref = ref or gdate or game.get("updated")
            retry = known.get("estado") in ("revisar_luego", "error", "sin_spectrum") and not known.get("uploads")
            baseline = (not only_url and (is_new or retry) and
                        ((ref and ref <= al_dia) or (c.get("muro") and not ref and not st.get("muro_iniciado"))))
            if game["price_value"] > 0 and not game["nyop"]:
                known.update(estado="de_pago", fecha=gdate)
                report["omitidos"].append({"url": url, "titulo": game["title"], "motivo": f"de pago ({game['price']})"})
                self.log(f"   de pago ({game['price']}): no se descarga")
                continue
            ups = self.list_uploads(game)
            via = ups[0].get("via") if ups else None
            if baseline or (not only_url and known.get("via") and via and known["via"] != via and known.get("uploads")):
                if not baseline:
                    # Cambió la forma de leer los archivos (p. ej. ahora hay clave API): se
                    # renuevan las huellas sin descargar, para no bajarlo todo otra vez.
                    known.update(uploads={_ukey(u): f"{u.get('updated')}|{u.get('size')}" for u in ups}, via=via)
                    self.log("   cambió la forma de leer sus archivos (p. ej. ahora con clave API): se toma como referencia")
                    continue
                known.update(estado="base", fecha=gdate, titulo=game["title"], via=via,
                             uploads={_ukey(u): f"{u.get('updated')}|{u.get('size')}" for u in ups})
                report["base"] += 1
                report.setdefault("base_lista", []).append({"url": url, "titulo": game["title"], "fecha": ref})
                self.log(f"   publicado/actualizado el {ref} (ya lo tienes al día): se apunta sin descargar")
                continue
            if not ups:
                known.update(estado="revisar_luego", fecha=gdate, intentos=known.get("intentos", 0) + 1)
                report["omitidos"].append({"url": url, "titulo": game["title"],
                                           "motivo": "no se ven archivos descargables (¿pon tu precio sin clave API?)"})
                continue
            prev = known.get("uploads") or {}
            # Las huellas solo valen si de verdad se descargó o si se apuntó como conocido por su
            # fecha (hasta la fecha "al día"). Las que quedaron de revisiones con fallos, no.
            legit = _legit_ref(known, al_dia)
            if prev and not legit:
                self.log("   la referencia anterior de este juego no es fiable: se vuelve a mirar entero")
                prev = {}
            game_txt = " ".join([game["title"], game.get("tags_text", ""), game.get("platforms", "")])
            all_txt = game_txt + " " + game.get("description", "")[:3000] + " " + " ".join(u.get("filename") or "" for u in ups)
            if (NEXT_TEXT.search(game_txt) and not CLASSIC_TEXT.search(all_txt)) or (ups and all(os.path.splitext(u.get("filename") or "")[1].lower() in NEXT_FILES for u in ups)):
                known.update(estado="next", fecha=gdate, titulo=game["title"])
                report["omitidos"].append({"url": url, "titulo": game["title"], "motivo": "juego de ZX Spectrum Next (se ignoran)"})
                self.log("   juego de ZX Spectrum Next: se ignora")
                continue
            spec_files = any(os.path.splitext(u.get("filename") or "")[1].lower() in UNAMBIGUOUS for u in ups)
            if not spec_files and (OTHER_SYSTEMS.search(game_txt) or
                                   not SPECTRUM_TEXT.search(game_txt + " " + game.get("description", "")[:3000])):
                known.update(estado="otro_sistema", fecha=gdate, titulo=game["title"])
                if not c.get("muro"):
                    report["omitidos"].append({"url": url, "titulo": game["title"], "motivo": "no parece de ZX Spectrum"})
                self.log("   no parece de ZX Spectrum: se ignora")
                continue
            wanted = []
            why: List[str] = []
            for u in ups:
                fn = u.get("filename") or ""
                e = os.path.splitext(fn)[1].lower()
                plats = set(u.get("platforms") or []) & {"windows", "apple", "osx", "tux", "linux", "android"}
                if e not in UNAMBIGUOUS and OTHER_SYSTEMS.search(fn.replace("_", " ").replace("-", " ")):
                    why.append(f"{fn} (otro sistema)")
                elif e in ARCHIVES and re.search(r"(^|[^a-z])(web|html5?|browser|online|itch)([^a-z]|$)", fn.lower()):
                    why.append(f"{fn} (versión para el navegador)")
                elif e in NEXT_FILES or (NEXT_TEXT.search(game_txt + " " + game.get("description", "")[:3000])
                                         and re.search(r"(^|[^a-z])next([^a-z]|$)", fn.lower())):
                    why.append(f"{fn} (versión Next)")
                elif e in NOT_SPECTRUM or (plats and e not in SPECTRUM_FILES):
                    why.append(f"{fn} (para {'/'.join(sorted(plats)) or 'PC'})")
                elif e and e not in SPECTRUM_FILES and e not in ARCHIVES and e not in OTHER_ARCHIVES:
                    why.append(f"{fn} (formato {e} no es de Spectrum)")
                else:
                    sig = f"{u.get('updated')}|{u.get('size')}"
                    if not only_url and _ukey(u) in prev and prev[_ukey(u)] == sig:
                        why.append(f"{fn} (sin cambios desde la última vez)")
                        continue
                    u["sig"] = sig
                    wanted.append(u)
            for w in why:
                self.log(f"   no se descarga {w}")
            if not wanted:
                only_same = any(w.endswith("(sin cambios desde la última vez)") for w in why)
                if known.get("estado") not in ("base",):
                    known.update(estado="descargado" if prev else "sin_spectrum", fecha=gdate)
                if not only_same:
                    self.debug_dump(url, game.get("_html") or "")
                    report["omitidos"].append({"url": url, "titulo": game["title"],
                                               "motivo": "ningún archivo de Spectrum para descargar: " + ("; ".join(why) or
                                                         f"la ficha no muestra archivos ({len(ups)})")})
                elif known.get("estado") == "base":
                    self.log(f"   apuntado como 'ya lo tengo' por su fecha ({known.get('fecha')}, hasta tu fecha al día {al_dia})")
                    report.setdefault("base_lista", []).append({"url": url, "titulo": game["title"], "fecha": known.get("fecha")})
                else:
                    self.log("   ya descargado antes y sin archivos nuevos")
                continue
            if not only_url and (prev or c.get("recheck") or (c.get("muro") and not is_new)
                                 or (c.get("muro") and re.search(r"updat|actualiz|new version|nueva versi", c.get("evento") or "", re.I))):
                entry["actualizacion"] = True
            if c.get("evento"):
                entry["evento"] = c["evento"]
            if c.get("post"):
                entry["post"] = c["post"]
                entry["post_url"] = c.get("post_url")
            gdir = os.path.join(cache, _safe_filename(urllib.parse.urlparse(url).netloc.split(".")[0] + "__" + url.rsplit("/", 1)[-1]))
            files: List[Dict[str, Any]] = []
            extras_all: List[str] = []
            for u in wanted:
                if simulate:
                    files.append({"orig": u.get("filename") or "?", "src": None})
                    continue
                try:
                    p = self.download_upload(game, u, gdir)
                    self.log(f"   descargado {os.path.basename(p)}")
                except Exception as e:
                    entry["avisos"].append(f"{u.get('filename')}: {e}")
                    self.log(f"   ERROR descargando {u.get('filename')}: {e}")
                    continue
                e = os.path.splitext(p)[1].lower()
                if e in OTHER_ARCHIVES:
                    entry["avisos"].append(f"{os.path.basename(p)}: comprimido {e} (ábrelo tú; está en la caché)")
                    continue
                xdir = os.path.join(gdir, "_extraido")
                os.makedirs(xdir, exist_ok=True)
                spec, extras = self._spectrum_files_from(p, xdir)
                extras_all += extras
                for s in spec:
                    files.append({"orig": os.path.basename(s), "src": s, "upload": u.get("filename")})
                if not spec:
                    entry["avisos"].append(f"{os.path.basename(p)}: no lleva archivos de Spectrum")
                prev[_ukey(u)] = u["sig"]
            known["uploads"] = prev
            known["via"] = via
            game["_files"] = files
            if entry["avisos"] and not files:
                self.debug_dump(url, game.get("_html") or "")
            if not files:
                if any("no lleva archivos de Spectrum" not in a for a in entry["avisos"]):
                    # falló la descarga: se reintenta en las próximas vueltas
                    known.update(estado="revisar_luego", fecha=gdate, intentos=known.get("intentos", 0) + 1)
                else:
                    known.update(estado="sin_spectrum", fecha=gdate)
                report["omitidos"].append({"url": url, "titulo": game["title"], "motivo": "; ".join(entry["avisos"]) or "sin archivos de Spectrum"})
                continue

            self._finish(entry, game, files, extras_all, simulate, report, temp)
            if not simulate:
                known.update(estado="descargado", fecha=gdate, titulo=game["title"], intentos=0, bajado=True)

        if direct_items:
            self.process_direct(direct_items, st, report, al_dia, simulate, temp, cache, say)
        report["fin"] = _ts()
        report["log"] = self.log_lines[-400:]
        if not simulate and not only_url:
            st["runs"] += 1
            if self.cfg.get("muro_activo") and self.cfg.get("itch_cookie"):
                st["muro_iniciado"] = True
                if not any("muro" in e for e in report["errores"]):
                    st["muro_ultima_lectura"] = started
        if not simulate:
            st["ultima"] = _ts()
            self.save_state(st)
        if report["juegos"] or report["omitidos"] or report["errores"] or report["base"] or only_url or simulate:
            self._save_report(report)   # las vueltas sin nada nuevo no llenan la lista
        return report

    def _finish(self, entry, game, files, extras_all, simulate, report, temp) -> None:
        """Nombres TOSEC (+IA), destinos y copia a TEMP de los archivos de un juego."""
        # 4. nombres (+ IA si hace falta)
        self.names_for(game, files, None)
        need_meta = any(f["dudas"] for f in files)
        ia = None
        first_name = files[0]["tosec"]
        pre = self.destinations(first_name, game, [])
        strong = any(x["conf"] >= 0.6 for x in pre["especiales"])
        ia = self.ia_opinion(game, files, need_meta, not strong)
        if ia:
            if ia.get("es_spectrum") is False:
                entry["avisos"].append("la IA cree que esto no es un juego de Spectrum: revísalo")
            self.names_for(game, files, ia)
            entry["ia"] = True

        # 5. destinos y copia a TEMP
        for f in files:
            d = self.destinations(f["tosec"], game, (ia or {}).get("carpetas") or [])
            f["destinos"] = d
            f["temp"] = None
            if simulate or not f.get("src"):
                continue
            if d["ya_tienes"]:
                if not entry.get("actualizacion"):
                    f["estado"] = "ya_lo_tienes"
                    continue
                # versión nueva con el mismo nombre que el que tienes: se deja en TEMP para que compares
                f.setdefault("dudas", []).append("se llama igual que el que ya tienes: pon la versión (vX.X) si la sabes")
            os.makedirs(temp, exist_ok=True)
            target = os.path.join(temp, f["tosec"])
            if os.path.exists(target):
                if _same_file(target, f["src"]):
                    f["estado"] = "ya_en_temp"
                    f["temp"] = f["tosec"]
                    continue
                b, e = os.path.splitext(f["tosec"])
                k = 2
                while os.path.exists(os.path.join(temp, f"{b}[a{k}]{e}")):
                    k += 1
                f["tosec"] = f"{b}[a{k}]{e}"
                target = os.path.join(temp, f["tosec"])
            shutil.copy2(f["src"], target)
            f["temp"] = f["tosec"]
            f["estado"] = "en_temp"
        if extras_all and not simulate:
            gbase = re.match(r"^(.*?\(\w+\)\([^)]*\))", files[0]["tosec"])
            xd = os.path.join(temp, "_EXTRAS", gbase.group(1) if gbase else os.path.splitext(files[0]["tosec"])[0])
            os.makedirs(xd, exist_ok=True)
            for x in extras_all:
                shutil.copy2(x, os.path.join(xd, os.path.basename(x)))
            entry["extras"] = os.path.relpath(xd, temp)
        entry["archivos"] = [{k: v for k, v in f.items() if k != "src"} for f in files]
        report["juegos"].append(entry)
        if entry.get("actualizacion"):
            report["actualizados"] += 1

    def _save_report(self, report: Dict[str, Any]) -> None:
        d = self.path("novedades_informes")
        os.makedirs(d, exist_ok=True)
        if not report.get("_guardado"):
            base, k = report["id"], 1
            while os.path.exists(os.path.join(d, f"{report['id']}.json")):
                k += 1
                report["id"] = f"{base}_{k}"
            report["_guardado"] = True
        _write_json(os.path.join(d, f"{report['id']}.json"), report)
        files = sorted(os.listdir(d))
        for old in files[:-60]:
            try:
                os.remove(os.path.join(d, old))
            except OSError:
                pass

    def reports(self) -> List[Dict[str, Any]]:
        d = self.path("novedades_informes")
        if not os.path.isdir(d):
            return []
        out = []
        for fn in sorted(os.listdir(d), reverse=True)[:60]:
            r = _read_json(os.path.join(d, fn), None)
            if r:
                out.append({"id": r["id"], "inicio": r.get("inicio"), "juegos": len(r.get("juegos", [])),
                            "simulacion": bool(r.get("simulacion")), "base": r.get("base", 0),
                            "archivos": sum(len(j.get("archivos", [])) for j in r.get("juegos", [])),
                            "errores": len(r.get("errores", []))})
        return out

    def report(self, rid: str) -> Optional[Dict[str, Any]]:
        return _read_json(os.path.join(self.path("novedades_informes"), f"{_safe_filename(rid)}.json"), None)

    # ----- 6. Telegram -----
    def telegram(self, text: str) -> None:
        tok = (self.cfg.get("telegram_token") or "").strip()
        chat = str(self.cfg.get("telegram_chat_id") or "").strip()
        if not tok or not chat:
            raise RuntimeError("falta el token del bot o el chat de Telegram")
        for chunk in _chunks(text, 3800):
            body = urllib.parse.urlencode({"chat_id": chat, "text": chunk, "parse_mode": "HTML",
                                           "disable_web_page_preview": "true"}).encode()
            req = urllib.request.Request(f"https://api.telegram.org/bot{tok}/sendMessage", data=body)
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.loads(r.read().decode())
                if not d.get("ok"):
                    raise RuntimeError(d.get("description") or "Telegram no acepta el mensaje")

    def telegram_find_chat(self) -> Optional[Dict[str, Any]]:
        tok = (self.cfg.get("telegram_token") or "").strip()
        if not tok:
            raise RuntimeError("primero pega el token del bot")
        with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/getUpdates", timeout=30) as r:
            d = json.loads(r.read().decode())
        for u in reversed(d.get("result") or []):
            msg = u.get("message") or u.get("channel_post") or {}
            ch = msg.get("chat")
            if ch:
                return {"id": ch.get("id"), "nombre": ch.get("title") or ch.get("first_name") or ch.get("username")}
        return None

    def itch_check(self) -> Dict[str, Any]:
        key = (self.cfg.get("itch_api_key") or "").strip()
        if not key:
            raise RuntimeError("no hay clave API de itch.io")
        if looks_like_cookie(key):
            raise RuntimeError("eso que has pegado es la cookie de sesión, no la clave API. La clave API se crea en "
                               "itch.io → Settings → API keys → Generate new API key (son unas 40 letras y números)")
        try:
            d = self.web.json("https://api.itch.io/profile", secret_headers={"Authorization": key})
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise RuntimeError("itch.io no acepta esa clave API (403): genera una nueva en Settings → API keys")
            raise
        u = d.get("user") or {}
        return {"usuario": u.get("username"), "nombre": u.get("display_name")}


def _legit_ref(known: Dict[str, Any], al_dia: str) -> bool:
    """¿Es fiable lo apuntado de este juego? Solo si se descargó de verdad o si se dio por
    conocido por su fecha (hasta la fecha "al día")."""
    return bool(known.get("bajado")
                or (known.get("estado") == "descargado" and known.get("intentos", -1) == 0)   # bajado antes del 29/11
                or (known.get("estado") == "base" and known.get("fecha") and str(known["fecha"]) <= al_dia)
                or known.get("estado") in ("de_pago", "next", "otro_sistema", "antiguo"))


def _ukey(u: Dict[str, Any]) -> str:
    return str(u.get("id")) if u.get("id") else "f:" + (u.get("filename") or "").lower()


def looks_like_cookie(v: str) -> bool:
    v = (v or "").strip()
    return v.startswith("eyJ") or "%3D" in v.upper() or len(v) > 80


def _same_file(a: str, b: str) -> bool:
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        ha, hb = hashlib.md5(), hashlib.md5()
        with open(a, "rb") as fa, open(b, "rb") as fb:
            ha.update(fa.read())
            hb.update(fb.read())
        return ha.digest() == hb.digest()
    except OSError:
        return False


def _chunks(text: str, n: int) -> List[str]:
    out, cur = [], ""
    for block in text.split("\n\n"):
        if len(cur) + len(block) + 2 > n and cur:
            out.append(cur)
            cur = ""
        cur += (("\n\n" if cur else "") + block)
    if cur:
        out.append(cur)
    return out


def _esc(s: Any) -> str:
    return _html.escape(str(s or ""), quote=False)


def telegram_summary(report: Dict[str, Any], max_dest: int = 3) -> Optional[str]:
    juegos = report.get("juegos") or []
    if not juegos and not report.get("errores"):
        return None
    nfiles = sum(len(j.get("archivos", [])) for j in juegos)
    lines = [f"🎮 <b>Novedades itch.io</b> — {len(juegos)} juego(s), {nfiles} archivo(s) en TEMP"]
    for j in juegos:
        block = [("🔄 <b>Versión nueva:</b> " if j.get("actualizacion") else "🆕 ") +
                 f"<b>{_esc(j['titulo'])}</b> — {_esc(', '.join(j['autores']))}"]
        for f in j.get("archivos", []):
            est = f.get("estado")
            icon = "📄" if est in ("en_temp", "ya_en_temp") else ("♻️" if est == "ya_lo_tienes" else "📄")
            block.append(f"{icon} <code>{_esc(f.get('tosec'))}</code>")
            d = f.get("destinos") or {}
            if est == "ya_lo_tienes":
                block.append(f"   ya lo tienes en {_esc(d.get('ya_tienes', [''])[0])}")
                continue
            for s in d.get("sustituye", [])[:2]:
                block.append(f"   🔁 sustituye a {_esc(s['old'])} ({s['collection']})")
            esp = [x for x in d.get("especiales", []) if x["collection"] == "FE"][:max_dest]
            esp_ts = [x for x in d.get("especiales", []) if x["collection"] == "TS"][:max_dest]
            for x in esp:
                block.append(f"   📁 FE: {_esc(x['dir'])} <i>({_esc(x['reason'][:70])})</i>")
            for x in esp_ts:
                block.append(f"   📁 TS: {_esc(x['dir'])}")
            if not esp and not esp_ts:
                norm = (d.get("normales") or {}).get("FE") or []
                main = [x for x in norm if x.startswith("01 AÑOS")][:1] or norm[:1]
                if main:
                    block.append(f"   📁 FE: {_esc(main[0])} (solo destinos normales)")
            if f.get("dudas"):
                block.append(f"   ⚠️ {_esc('; '.join(f['dudas']))}")
        for a in j.get("avisos", [])[:3]:
            block.append(f"   ⚠️ {_esc(a)}")
        block.append(f"🔗 {_esc(j['url'])}")
        lines.append("\n".join(block))
    om = report.get("omitidos") or []
    pay = [o for o in om if o["motivo"].startswith("de pago")]
    if pay:
        lines.append("💰 De pago (no descargados): " + ", ".join(f"<a href=\"{_esc(o['url'])}\">{_esc(o['titulo'])}</a>" for o in pay[:10]))
    if report.get("errores"):
        lines.append("❌ Errores: " + _esc("; ".join(report["errores"][:5])))
    return "\n\n".join(lines)
