#!/usr/bin/env python3
"""Extract structured abstracts from the IOC 2026 abstract books.

Reads the three abstract-book PDFs at the repository root and writes
  data/abstracts.json         one object per talk / poster / session intro
  data/abstracts_issues.md    entries that could not be parsed cleanly

Parsing relies on the typography of the books (via pdfplumber):
  date line      Aptos ~10pt, "Tuesday December 1. 10:00hrs[. R 22-23]"
  poster id      Aptos ~10.6pt, "P1-04"
  session header bold 13.9pt, coloured (brown / dark grey), e.g. "S 01: ...", "O 05a: ..."
  title          bold 13.9pt, black, right after a date line / poster id
  presenter      bold 12pt, blue/teal
  affiliation    12pt, centred, affiliation colour
  co-authors     12pt, centred, "Name, Affiliation" (name and affiliation in different colours)
  abstract       12pt, black, justified from the left margin

The "ff" ligature is mis-encoded in these PDFs: depending on book and font it
comes out as "^", "X", "a", "I", "U" or "@".  It always keeps the width of the
ff glyph, so it is repaired per character from its width (see fix_ff_chars).

Usage:  python scripts/extract_abstracts.py   (needs pdfplumber)
"""
from __future__ import annotations

import json
import re
import statistics
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BOOKS = {
    1: ROOT / "Abstracts-Book-1-Plenaries-and-Symposia.pdf",
    2: ROOT / "Abstracts-Book-2-Round-Table_Symposia-Workshops-and-Oral-Sessions.pdf",
    3: ROOT / "Abstracts-Book-3-Posters.pdf",
}

PAGE_CENTER = 595.2 / 2
LEFT_MARGIN = 72.0
HEADER_BOTTOM = 70.0     # running header "International Ornithological Congress / Mérida ..."
FOOTER_TOP = 785.0       # page number
X_TOL = 1.5              # min gap (pt) between chars that counts as a space

# Width / font-size of the ff ligature glyph per font (measured on the books).
FF_WIDTH = {"Aptos": 0.603, "Aptos-Bold": 0.67, "Aptos-Italic": 0.577}
LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "ft", "ﬆ": "st",
             " ": " ", " ": " ", "​": "", "﻿": ""}

MONTHS = {"november": 11, "december": 12}
DATE_RE = re.compile(
    r"^\s*(Mon|Tue|Wed|Thu|Thr|Fri|Sat|Sun)[a-z]*\.?,?\s+"
    r"(November|December|Nov|Dec)\.?\s+(\d{1,2})\s*[.,:]?\s*"
    r"(\d{1,2})(?:\s*[:.]\s*(\d{2}))?\s*(?:hrs?|h)?\.?\s*"
    r"(?:[,.]?\s*(?:R|Room)\.?\s*(.+?))?\s*$",
    re.IGNORECASE,
)
POSTER_ID_RE = re.compile(r"^\s*(P\s*\d+\s*-\s*\d+[A-Za-z]?)\s*$")
SESSION_RE = re.compile(r"^\s*(S\s*\d+|O\s*\d+\s*[ab]?|RTS\s*\d+)\s*[:.]?\s*(.*)$")
WORKSHOP_RE = re.compile(r"^\s*Workshop\s*(\d+)\s*:\s*(?:Workshop\s*:\s*)?(.*)$", re.IGNORECASE)
ROOM_RE = re.compile(r"^\s*Room\s+(.+?)\s*$", re.IGNORECASE)

EXTRA_TOPICS = {"biogeography", "systematics", "phylogeography", "macroecology"}

SURNAME_PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "di", "da", "dos", "das",
                     "du", "la", "le", "ter", "ten", "zu", "y", "st", "st."}


# --------------------------------------------------------------------------- text utils

def clean_text(s: str) -> str:
    for k, v in LIGATURES.items():
        s = s.replace(k, v)
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r"[ \t]+", " ", s)
    return s.strip()


def ascii_fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def slugify(s: str) -> str:
    s = ascii_fold(s).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "x"


def surname_of(name: str) -> str:
    toks = [t for t in re.split(r"\s+", name.strip()) if t]
    if not toks:
        return ""
    # drop trailing suffixes
    while len(toks) > 1 and toks[-1].rstrip(".").lower() in {"jr", "sr", "ii", "iii", "iv", "phd"}:
        toks.pop()
    out = [toks[-1]]
    i = len(toks) - 2
    while i > 0 and toks[i].lower() in SURNAME_PARTICLES:
        out.insert(0, toks[i])
        i -= 1
    return " ".join(out)


def join_lines(lines: list[str]) -> str:
    """Join wrapped lines; a trailing hyphen is kept (compound) but no space is added."""
    out = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if not out:
            out = ln
        elif out.endswith("-") and not out.endswith(" -"):
            out += ln
        else:
            out += " " + ln
    return out


def color_key(c) -> tuple:
    col = c.get("non_stroking_color")
    if col is None:
        return (0.0,)
    if isinstance(col, (int, float)):
        col = (col,)
    try:
        return tuple(round(float(x), 2) for x in col)
    except TypeError:
        return (str(col),)


def is_blackish(col: tuple) -> bool:
    try:
        return all(abs(float(x)) < 0.02 for x in col)
    except ValueError:
        return False


def base_font(fontname: str) -> str:
    return fontname.split("+", 1)[-1]


# --------------------------------------------------------------------------- ligature repair

def fix_ff_chars(pdf) -> int:
    """Rewrite chars that are really the ff ligature. Returns the number fixed."""
    widths: dict[tuple, Counter] = defaultdict(Counter)
    for page in pdf.pages:
        for c in page.chars:
            if c["size"] > 0:
                widths[(base_font(c["fontname"]), c["text"])][round(c["width"] / c["size"], 3)] += 1

    def natural_width(font, text):
        ff = FF_WIDTH.get(font)
        others = [(w, n) for w, n in widths[(font, text)].items() if ff is None or abs(w - ff) > 0.0015]
        if not others:
            return None
        return max(others, key=lambda x: x[1])[0]

    nfix = 0
    for page in pdf.pages:
        chars = page.chars
        for i, c in enumerate(chars):
            font = base_font(c["fontname"])
            ff = FF_WIDTH.get(font)
            t = c["text"]
            if ff is None or len(t) != 1 or c["size"] <= 0 or t.isspace():
                continue
            if abs(c["width"] / c["size"] - ff) > 0.0015:
                continue
            nat = natural_width(font, t)
            if t.isalnum():
                if nat is None or abs(nat - ff) < 0.01:
                    continue          # a genuine letter that just happens to be this wide
            elif t not in "^@":
                continue
            prev = chars[i - 1]["text"] if i > 0 else " "
            if not (prev.isalpha() or prev in " (\"“'‘-"):
                continue
            c["text"] = "ff"
            nfix += 1
    return nfix


# --------------------------------------------------------------------------- line model

class Line:
    __slots__ = ("page", "top", "bottom", "x0", "x1", "text", "size", "bold", "colors",
                 "runs", "fonts")

    def __init__(self, page_no, raw):
        chars = [c for c in raw["chars"] if c["text"].strip()]
        self.page = page_no
        self.top = raw["top"]
        self.bottom = raw["bottom"]
        self.x0 = raw["x0"]
        self.x1 = raw["x1"]
        self.text = clean_text(raw["text"])
        sizes = Counter(round(c["size"], 1) for c in chars)
        self.size = sizes.most_common(1)[0][0] if sizes else 0
        nb = sum("Bold" in c["fontname"] for c in chars)
        self.bold = bool(chars) and nb >= 0.6 * len(chars)
        self.colors = Counter(color_key(c) for c in chars)
        self.fonts = Counter(base_font(c["fontname"]) for c in chars)
        # colour runs over the raw chars (spaces inherit the previous colour)
        # (spaces are often not encoded as chars: insert one where the gap is wide)
        runs = []
        prev = None
        for c in sorted(raw["chars"], key=lambda c: c["x0"]):
            txt = c["text"]
            if prev is not None and txt == prev["text"] and abs(c["x0"] - prev["x0"]) < 0.5:
                continue                      # duplicated (overprinted) glyph
            if prev is not None and c["x0"] - prev["x1"] > X_TOL and not txt.isspace() \
                    and not prev["text"].isspace():
                txt = " " + txt
            col = color_key(c) if c["text"].strip() else (runs[-1][0] if runs else color_key(c))
            if runs and runs[-1][0] == col:
                runs[-1][1] += txt
            elif txt.startswith(" ") and runs:
                runs[-1][1] += " "
                runs.append([col, txt[1:]])
            else:
                runs.append([col, txt])
            prev = c
        self.runs = [(col, txt) for col, txt in runs]

    @property
    def centered(self):
        return abs((self.x0 + self.x1) / 2 - PAGE_CENTER) < 4 and self.x0 > LEFT_MARGIN + 0.8

    @property
    def main_color(self):
        return self.colors.most_common(1)[0][0] if self.colors else (0.0,)

    def __repr__(self):
        return f"<p{self.page} {self.top:.0f} x{self.x0:.0f} s{self.size} b{int(self.bold)} {self.main_color} {self.text[:60]!r}>"


def read_lines(pdf) -> list[Line]:
    lines = []
    for pno, page in enumerate(pdf.pages, start=1):
        for raw in page.extract_text_lines(return_chars=True, strip=True, x_tolerance=X_TOL):
            if raw["top"] < HEADER_BOTTOM or raw["top"] > FOOTER_TOP:
                continue
            ln = Line(pno, raw)
            if ln.text:
                lines.append(ln)
    return lines


def page_label_offset(pdf) -> int:
    """Book 2/3 print continuous page numbers; return printed - physical (mode)."""
    diffs = Counter()
    for pno, page in enumerate(pdf.pages, start=1):
        for raw in page.extract_text_lines(strip=True):
            if raw["top"] > FOOTER_TOP and re.fullmatch(r"\d{1,3}", raw["text"].strip()):
                diffs[int(raw["text"]) - pno] += 1
    return diffs.most_common(1)[0][0] if diffs else 0


# --------------------------------------------------------------------------- classification

def is_date_line(ln: Line):
    if ln.size > 11.5 or ln.bold:
        return None
    return DATE_RE.match(ln.text)


def parse_date(m) -> tuple[str | None, str | None, str | None]:
    month = 11 if m.group(2).lower().startswith("nov") else 12
    day = int(m.group(3))
    hh = int(m.group(4))
    mm = int(m.group(5) or 0)
    room = m.group(6)
    if room:
        room = re.sub(r"^(R|Room)\s*", "", room.strip(" .,"), flags=re.I) or None
    return f"2026-{month:02d}-{day:02d}", f"{hh:02d}:{mm:02d}", room


def is_title_line(ln: Line) -> bool:
    return ln.bold and ln.size >= 13.0 and ln.size < 16


def is_presenter_line(ln: Line) -> bool:
    return ln.bold and 11.0 <= ln.size < 13.0 and not is_blackish(ln.main_color)


# --------------------------------------------------------------------------- entry assembly

INSTITUTION_WORDS = set("""
university universidad universidade université universität universitat universita università uni
institute institut instituto istituto college colegio museum museo muséum musée department departamento
dept faculty facultad faculté facultade school escuela laboratory laboratorio lab center centre centro
society sociedad foundation fundación fundacion fundação ciencias sciences science research investigación
investigacion investigaciones national nacional natural naturelle naturales ecology ecología ecologia biology
biología biologia zoology zoología academy academia agency service servicio survey conservation conservancy
trust program programa network observatory station estación estacion unit unidad group grupo ministry
secretaría secretaria government gobierno office council consejo association asociación asociacion alliance
partners wildlife environment environmental fish forest forestry ornithology ornitología ornithological
audubon conicet cnrs csic inc ltd llc gmbh federal state county city hospital zoo garden gardens herbarium
cooperative initiative project proyecto consulting consultant consultants independent retired organization
organización ngo campus posgrado postgraduados graduate collection collections biodiversity biodiversidad
agricultural agriculture agrícola resources recursos management manejo protection protección reserve
reserva park parque studies estudios division división section sección committee comité institution
international internacional global america americas nature naturaleza birdlife pronatura bioversity
""".split())
INSTITUTION_PREFIXES = ("univers", "institu", "laborat", "departm", "facult", "conserv", "investig", "ministr",
                        "secretar", "observat", "ornitho", "ornito", "foundat", "fundac", "environm", "ecolog",
                        "biolog", "zoolog", "scienc", "cienc", "museu")
NAME_PARTICLES = {"de", "da", "del", "della", "der", "den", "di", "do", "dos", "das", "du", "van", "von", "y",
                  "e", "la", "le", "les", "ter", "ten", "zu", "bin", "binti", "al", "el", "st.", "mc", "o'"}


def looks_like_name(s: str, strict: bool = True) -> bool:
    """Heuristic: is `s` a person's name (as opposed to an affiliation fragment)?"""
    s = s.strip(" ,;")
    if not s or re.search(r"[\d()/&@;:|\[\]“”\"]", s):
        return False
    toks = s.split()
    if not (2 if strict else 1) <= len(toks) <= (6 if strict else 7):
        return False
    upper = 0
    for t in toks:
        low = t.lower().strip(".,'’")
        if low in INSTITUTION_WORDS or low.startswith(INSTITUTION_PREFIXES):
            return False
        if t.lower() in NAME_PARTICLES:
            continue
        if t[0].isupper() or re.fullmatch(r"([A-Z]\.)+-?([A-Z]\.)*", t):
            upper += 1
        else:
            return False
    return upper >= (2 if strict else 1)


CONTINUES = re.compile(r"(,|-|–|/|\b(of|de|del|der|and|y|et|e|for|the|la|di|da|do|for|und|&))\s*$", re.IGNORECASE)


def split_header(lines: list[Line]):
    """Split the header lines after the presenter into (presenter affiliation, co-authors, room).

    A co-author line is "Name, Affiliation".  In most books the name is printed in a
    near-black colour and the affiliation in another colour; when colours do not help
    (single-colour lines) the name is recognised by its shape (looks_like_name).
    Other lines continue the previous affiliation.
    """
    room = None
    content = []
    for ln in lines:
        m = ROOM_RE.match(ln.text)
        if m and len(ln.text) < 25:
            room = m.group(1)
            continue
        content.append(ln)

    presenter_aff: list[str] = []
    coauthors: list[dict] = []
    prev_text = ""
    for idx, ln in enumerate(content):
        runs = [(c, t) for c, t in ln.runs if t != ""]
        vis = [(c, t) for c, t in runs if t.strip()]
        text = ln.text
        lead_black = bool(vis) and is_blackish(vis[0][0])
        # split the line at the first colour change
        lead, rest, in_lead = "", "", True
        for c, t in runs:
            if in_lead and (not t.strip() or c == vis[0][0]):
                lead += t
            else:
                in_lead = False
                rest += t
        lead, rest = clean_text(lead), clean_text(rest)
        two_colour = lead_black and bool(rest.strip(" ,"))
        m = re.match(r"^([^,]+?)\s*,\s*(.*)$", text)
        name = aff = None
        if two_colour:
            if lead.endswith(",") and looks_like_name(lead, strict=False):
                name, aff = lead.rstrip(", "), rest.lstrip(", ")
            elif rest.startswith(",") and looks_like_name(lead, strict=False):
                name, aff = lead, rest.lstrip(", ")
            elif m and looks_like_name(m.group(1), strict=False):
                name, aff = m.group(1), m.group(2)
        elif lead_black and idx > 0:
            # whole line in the name colour: "Name," / "Name" / "Name, Affiliation"
            if m and looks_like_name(m.group(1), strict=False):
                name, aff = m.group(1), m.group(2)
            elif not m and looks_like_name(text, strict=True):
                name, aff = text, ""
        elif idx > 0 and m and not CONTINUES.search(prev_text) and looks_like_name(m.group(1), strict=True):
            # single (affiliation) colour, but clearly "Firstname Lastname, ..."
            name, aff = m.group(1), m.group(2)
        if name:
            coauthors.append({"name": name, "aff_lines": [aff] if aff else []})
        elif coauthors:
            coauthors[-1]["aff_lines"].append(text)
        else:
            presenter_aff.append(text)
        prev_text = text
    authors = [{"name": clean_name(a["name"]), "affiliation": clean_aff(join_lines(a["aff_lines"]))}
               for a in coauthors]
    return clean_aff(join_lines(presenter_aff)), authors, room, []


def clean_name(s: str) -> str:
    s = clean_text(s)
    s = re.sub(r"\s*[,;*]+$", "", s)
    s = re.sub(r"\s+\d+$", "", s)            # trailing affiliation index
    s = re.sub(r"\s*\(presenter\)$", "", s, flags=re.I)
    # "MarquetteMutchler" -> "Marquette Mutchler" (missing space between given and family name)
    s = re.sub(r"(?<=[a-zà-ÿ])(?=[A-Z][a-zà-ÿ]{2,})", " ", s) if " " not in s else s
    return s.strip()


def clean_aff(s: str) -> str:
    s = clean_text(s)
    return s.strip(" ,;")


def build_body(lines: list[Line]) -> str:
    """Join abstract body lines into paragraphs separated by blank lines."""
    if not lines:
        return ""
    paras: list[list[str]] = [[]]
    prev = None
    pitches = [b.top - a.top for a, b in zip(lines, lines[1:]) if a.page == b.page and 0 < b.top - a.top < 30]
    pitch = statistics.median(pitches) if pitches else 14.6
    for ln in lines:
        new_para = False
        if prev is not None:
            if ln.x0 > LEFT_MARGIN + 20 and ln.size >= 11.5:      # indented first line
                new_para = True
            elif ln.page == prev.page and ln.top - prev.top > 1.6 * pitch:
                new_para = True
            elif ln.size < 11 <= prev.size or (ln.size < 11 and re.match(r"^\d+\.\s", ln.text)):
                new_para = True                                  # reference list item
        if new_para and paras[-1]:
            paras.append([])
        paras[-1].append(ln.text)
        prev = ln
    return "\n\n".join(join_lines(p) for p in paras if p)


class Parser:
    def __init__(self, book: int, path: Path):
        self.book = book
        self.path = path
        self.entries: list[dict] = []
        self.issues: list[str] = []
        self.session = None          # dict(title, code, room, day, start)
        self.section = None          # "plenary" | "symposium" | ...

    def warn(self, entry_or_page, msg):
        """Record an issue; entries are rendered with their id once ids are assigned."""
        if isinstance(entry_or_page, dict):
            self.issues.append((entry_or_page, msg))
        else:
            self.issues.append(({"book": self.book, "page": entry_or_page + self.page_offset}, msg))

    def run(self):
        with pdfplumber.open(self.path) as pdf:
            nfix = fix_ff_chars(pdf)
            self.page_offset = page_label_offset(pdf)
            lines = read_lines(pdf)
        print(f"book {self.book}: {len(lines)} lines, {nfix} ff-ligatures repaired, page offset {self.page_offset}",
              file=sys.stderr)
        self.lines = lines
        self.topic_vocab = set(EXTRA_TOPICS)
        for k, ln in enumerate(lines):
            if is_title_line(ln) and not is_blackish(ln.main_color):
                m = SESSION_RE.match(ln.text)
                if m and m.group(2):
                    for part in re.split(r"\s*/\s*", m.group(2)):
                        self.topic_vocab.add(part.strip(' ".').lower())
        i = 0
        n = len(lines)
        pending_start = None   # (kind, payload, index)
        while i < n:
            ln = lines[i]
            t = ln.text
            compact = re.sub(r"\s+", "", t).upper()

            # ---- section dividers / poster session headers
            if ln.size >= 16:
                m = re.match(r"POSTERSESSION(\d+)", compact)
                if m:
                    self.session = {"title": f"Poster Session {m.group(1)}", "code": f"P{m.group(1)}",
                                    "room": None, "day": None, "start": None}
                    self.section = "poster"
                    # the session date follows on the next line(s)
                    j = i + 1
                    while j < n and j <= i + 3:
                        dm = DATE_RE.match(lines[j].text)
                        if dm:
                            d, s, r = parse_date(dm)
                            self.session.update(day=d, start=s, room=r)
                            i = j
                            break
                        j += 1
                elif "PLENAR" in compact:
                    self.section, self.session = "plenary", None
                elif "SYMPOSIA" in compact or "SYMPOSIUM" in compact:
                    self.section, self.session = "symposium", None
                i += 1
                continue
            if self.book == 1 and re.fullmatch(r"(PLENARY|SYMPOSIA)ABSTRACTS", compact):
                self.section = "plenary" if compact.startswith("PLEN") else "symposium"
                self.session = None
                i += 1
                continue

            # ---- entry starts
            dm = is_date_line(ln)
            pm = POSTER_ID_RE.match(t) if ln.size < 12 and not ln.bold else None
            if dm or pm:
                i = self.parse_entry(i, dm, pm)
                continue

            # ---- session header (coloured bold title not preceded by a date line)
            if is_title_line(ln):
                block = [ln]
                j = i + 1
                while j < n and is_title_line(lines[j]) and lines[j].page == ln.page \
                        and lines[j].top - block[-1].top < 25 and not ROOM_RE.match(lines[j].text):
                    block.append(lines[j])
                    j += 1
                text = join_lines([b.text for b in block])
                m = SESSION_RE.match(text)
                if m:
                    room = None
                    if j < n and ROOM_RE.match(lines[j].text) and lines[j].page == block[-1].page:
                        room = ROOM_RE.match(lines[j].text).group(1)
                        j += 1
                    code = re.sub(r"\s+", " ", m.group(1)).strip()
                    code = re.sub(r"^(S|O|RTS)\s*", r"\1 ", code)
                    self.session = {"title": clean_text(text).rstrip('".'), "code": code, "room": room,
                                    "day": None, "start": None}
                    if code.startswith("RTS"):
                        self.section = "round_table"
                    elif code.startswith("O"):
                        self.section = "oral"
                    elif code.startswith("S"):
                        self.section = "symposium"
                    # Any body text between the header and the first talk = session description
                    k = j
                    desc = []
                    while k < n and not is_date_line(lines[k]) and not is_title_line(lines[k]):
                        desc.append(lines[k])
                        k += 1
                    if desc:
                        self.session["description"] = build_body(desc)
                        self.entries.append(self.session_intro_entry(block[0], desc))
                    i = k
                    continue
                elif self.entries or self.section:
                    self.warn(ln.page, f"unrecognised bold heading skipped: {text[:80]!r}")
                i = j
                continue

            # ---- stray text outside entries (front matter etc.)
            if self.entries:
                self.warn(ln.page, f"stray line outside any entry: {t[:80]!r}")
            i += 1
        return self.entries

    def session_intro_entry(self, head: Line, desc: list[Line]) -> dict:
        s = self.session
        return {
            "book": self.book, "type": "symposium_intro", "session_title": s["title"],
            "session_code": s["code"], "topic_line": None, "title": s["title"],
            "presenter": {"name": None, "affiliation": None}, "authors": [],
            "abstract": build_body(desc), "day": None, "start": None, "room": s.get("room"),
            "poster_id": None, "page": head.page + self.page_offset,
        }

    def parse_entry(self, i: int, dm, pm) -> int:
        lines = self.lines
        n = len(lines)
        start_line = lines[i]
        entry = {"book": self.book, "page": start_line.page + self.page_offset}
        day = start = room = None
        poster_id = None
        if dm:
            day, start, room = parse_date(dm)
        if pm:
            poster_id = re.sub(r"\s+", "", pm.group(1)).upper()
            if self.session:
                day, start = self.session.get("day"), self.session.get("start")
        i += 1
        # a poster id may be followed by a date line or vice versa
        if i < n and pm and is_date_line(lines[i]):
            day, start, room = parse_date(is_date_line(lines[i]))
            i += 1
        # optional topic line(s) before the title (non-bold, short)
        topic = []
        while i < n and not is_title_line(lines[i]) and not is_presenter_line(lines[i]) \
                and not is_date_line(lines[i]) and len(topic) < 2 and len(lines[i].text) < 90 \
                and lines[i].size >= 11:
            topic.append(lines[i].text)
            i += 1
        # title
        title_lines = []
        while i < n and is_title_line(lines[i]):
            title_lines.append(lines[i])
            i += 1
        # A topic line printed in the title style right under the title (e.g. "Biogeography"):
        # last title line equal to a session topic, previous line not ending mid-phrase.
        if len(title_lines) >= 2:
            last = title_lines[-1].text.strip()
            if last[:1].isupper() and last.lower() in self.topic_vocab \
                    and not CONTINUES.search(title_lines[-2].text):
                topic.append(last)
                title_lines.pop()
        # presenter (may wrap over 2 lines)
        pres_lines = []
        while i < n and is_presenter_line(lines[i]):
            pres_lines.append(lines[i])
            i += 1
        # fallback: presenter printed as plain text (short centred name line followed by
        # an affiliation-coloured line)
        if not pres_lines and title_lines and i + 1 < n and lines[i].centered and not lines[i].bold \
                and looks_like_name(lines[i].text, strict=True) \
                and any(not is_blackish(c) for c in lines[i + 1].colors):
            pres_lines.append(lines[i])
            self.warn(entry, f"presenter not in presenter style, taken from plain line {lines[i].text!r}")
            i += 1
        # header zone: affiliations, co-authors, room (centred and/or in affiliation colours)
        header = []
        while i < n:
            ln = lines[i]
            if is_date_line(ln) or is_title_line(ln) or ln.size >= 16 or ln.bold:
                break
            if POSTER_ID_RE.match(ln.text) and ln.size < 12:
                break
            if not (10.5 < ln.size < 13):
                break
            prev = header[-1] if header else (pres_lines[-1] if pres_lines else
                                               (title_lines[-1] if title_lines else None))
            new_page = prev is not None and prev.page != ln.page
            gap = ln.top - prev.top if prev is not None and not new_page else 0
            coloured = any(not is_blackish(c) for c in ln.colors)
            if not pres_lines and not header and not coloured:
                break
            # header lines are centred and/or coloured; body text is black and justified.
            # A missing affiliation leaves a blank line, so coloured lines may follow a larger gap.
            if (new_page or gap < 19) and (ln.centered or coloured or ROOM_RE.match(ln.text)) \
                    or (not new_page and gap < 45 and coloured and ln.centered):
                header.append(ln)
                i += 1
                continue
            break
        # body
        body = []
        while i < n:
            ln = lines[i]
            if is_date_line(ln) or ln.size >= 16:
                break
            if POSTER_ID_RE.match(ln.text) and ln.size < 12 and not ln.bold:
                break
            if is_title_line(ln):
                break
            body.append(ln)
            i += 1

        title = clean_text(join_lines([t.text for t in title_lines]))
        presenter = clean_name(join_lines([p.text for p in pres_lines]))
        p_aff, coauthors, hroom, _ = split_header(header)
        room = room or hroom or (self.session or {}).get("room")
        session_title = (self.session or {}).get("title")
        session_code = (self.session or {}).get("code")

        etype = self.section or "oral"
        wm = WORKSHOP_RE.match(title)
        if wm:
            etype = "workshop"
            session_code = f"W{wm.group(1)}"
            session_title = f"Workshop {wm.group(1)}"
            title = wm.group(2).strip()
        elif poster_id:
            etype = "poster"
        elif etype == "symposium":
            etype = "symposium_talk"
        elif etype == "round_table":
            etype = "round_table"
        # Session intro: an entry whose title is the session title itself
        if session_title and etype in ("round_table", "symposium_talk", "oral") and title:
            st = re.sub(r"^\s*(S|O|RTS)\s*\d+\s*[ab]?\s*[:.]?\s*", "", session_title)
            if slugify(st)[:40] == slugify(title)[:40]:
                etype = "symposium_intro"

        authors = []
        if presenter:
            authors.append({"name": presenter, "affiliation": p_aff or None, "is_presenter": True})
        for a in coauthors:
            authors.append({"name": a["name"], "affiliation": a["affiliation"] or None, "is_presenter": False})

        entry.update({
            "type": etype,
            "session_title": session_title,
            "session_code": session_code,
            "topic_line": clean_text(" / ".join(topic)) if topic else None,
            "title": title,
            "presenter": {"name": presenter or None, "affiliation": p_aff or None},
            "authors": authors,
            "abstract": build_body(body),
            "day": day,
            "start": start,
            "room": room,
            "poster_id": poster_id,
        })
        # ---- sanity flags
        if not title:
            self.warn(entry, "empty title")
        if not presenter:
            self.warn(entry, "no presenter found")
        if not p_aff and presenter:
            self.warn(entry, "presenter has no affiliation")
        if len(entry["abstract"]) < 200 and etype != "symposium_intro":
            self.warn(entry, f"short abstract ({len(entry['abstract'])} chars)")
        if not day or not start:
            self.warn(entry, "no day/start time")
        if len(pres_lines) > 1:
            self.warn(entry, f"presenter spans {len(pres_lines)} lines: {presenter!r}")
        for a in coauthors:
            if not a["affiliation"]:
                self.warn(entry, f"co-author without affiliation: {a['name']!r}")
            if len(a["name"].split()) > 6 or len(a["name"]) > 60:
                self.warn(entry, f"suspicious co-author name: {a['name'][:80]!r}")
        if topic:
            self.warn(entry, f"topic line(s) detected: {topic}")
        self.entries.append(entry)
        return i


# --------------------------------------------------------------------------- main

def assign_ids(entries: list[dict]) -> None:
    seen = Counter()
    for e in entries:
        if e["type"] == "poster" and e.get("poster_id"):
            base = e["poster_id"]
        elif e["type"] == "symposium_intro" and not e.get("presenter", {}).get("name"):
            base = f"intro_{slugify(e.get('session_code') or e['title'])}"
        else:
            day = e.get("day") or "nodate"
            hhmm = (e.get("start") or "0000").replace(":", "")
            sur = surname_of(e["presenter"]["name"] or "") or "-".join(slugify(e["title"]).split("-")[:3])
            base = f"{day}_{hhmm}_{slugify(sur)}"
        seen[base] += 1
        e["id"] = base if seen[base] == 1 else f"{base}-{seen[base]}"


FIELD_ORDER = ["id", "book", "type", "session_code", "session_title", "topic_line", "title", "presenter",
               "authors", "abstract", "day", "start", "room", "poster_id", "page"]


def main():
    all_entries, issues = [], []
    for book, path in BOOKS.items():
        if not path.exists():
            sys.exit(f"missing {path}")
        p = Parser(book, path)
        all_entries.extend(p.run())
        issues.extend(p.issues)
    assign_ids(all_entries)
    out_entries = [{k: e.get(k) for k in FIELD_ORDER} for e in all_entries]

    # duplicate detection (same title + presenter)
    seen = {}
    for e in out_entries:
        key = (slugify(e["title"] or "")[:60], slugify(e["presenter"]["name"] or ""))
        if key in seen and e["title"]:
            issues.append((e, f"duplicate of {seen[key]}"))
        seen.setdefault(key, e["id"])

    # session codes printed with different titles (typos in the books, e.g. two "S 21")
    titles_by_code = defaultdict(set)
    for e in out_entries:
        if e["session_code"] and e["type"] != "poster":
            titles_by_code[(e["book"], e["session_code"])].add(e["session_title"])
    for (b, code), ts in sorted(titles_by_code.items()):
        if len(ts) > 1:
            issues.append(({"book": b, "page": "-"}, f"session code {code!r} used for {len(ts)} different sessions: "
                           + "; ".join(sorted(ts))))
    def render(ref, msg):
        where = f"book {ref.get('book')} p.{ref.get('page')}"
        if ref.get("id"):
            where += f" `{ref['id']}` {(ref.get('title') or '')[:60]!r}"
        return f"{where}: {msg}"
    issues = [render(r, m) for r, m in issues]

    DATA.mkdir(exist_ok=True)
    (DATA / "abstracts.json").write_text(json.dumps(out_entries, ensure_ascii=False, indent=1), encoding="utf-8")

    counts = Counter((e["book"], e["type"]) for e in all_entries)
    md = ["# Abstract extraction issues", "",
          "Generated by `scripts/extract_abstracts.py`. Entries listed here were extracted but may need a manual check.",
          "", "## Counts", "", "| book | type | n |", "|---|---|---|"]
    md += [f"| {b} | {t} | {n} |" for (b, t), n in sorted(counts.items())]
    md += ["", f"Total: {len(all_entries)} entries", ""]
    source = [x for x in issues if re.search(r"no affiliation|without affiliation|no presenter", x)]
    other = [x for x in issues if x not in source]
    md += ["## Needs a look (parser heuristics or book inconsistencies)", ""]
    md += [f"- {x}" for x in other] or ["- none"]
    md += ["", "## Missing in the source PDF (not a parsing error)", ""]
    md += [f"- {x}" for x in source] or ["- none"]
    md += ["", "## Notes", "",
           "- Date lines contain typos in the books (\"Thrusday\", \".\" vs \",\", \"hrs\" vs \" hrs\"); all are normalised.",
           "- Session-level rooms come from the session header (\"Room 21A\"); plenary rooms from the date line (\"R 22-23\").",
           "- Posters have no room in the books; day/start come from the poster-session header (17:00).",
           "- The ff ligature is mis-encoded in the PDFs and repaired from glyph widths; fi/fl ligatures are normalised.",
           "- Abstract paragraphs are separated by a blank line; reference lists are kept as separate paragraphs."]
    (DATA / "abstracts_issues.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    for (b, t), n in sorted(counts.items()):
        print(f"book {b} {t:16s} {n}", file=sys.stderr)
    print(f"{len(all_entries)} entries, {len(issues)} issues", file=sys.stderr)


if __name__ == "__main__":
    main()
