#!/usr/bin/env python3
"""Parse the IOC 2026 programme PDF (room x time grid) into data/programme.json.

Usage:  python scripts/parse_programme.py [Programa-271126.pdf] [data/programme.json]
Needs:  pip install pdfplumber

The PDF is a table per day: a time column on the left, then one column per room.
Presenters are printed in teal, session names in brown bold, titles in black.
We rebuild the grid from the thin border rectangles, then read words per cell.
"""
import json
import re
import sys
import unicodedata
from datetime import datetime, timedelta
from pathlib import Path

import pdfplumber

ROOT = Path(__file__).resolve().parent.parent
PDF = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "Programa-271126.pdf"
OUT = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "data" / "programme.json"

ROOMS8 = ["22-23", "21A", "21B", "25A", "25B", "26A", "26B", "27A"]
DAYS = {
    "monday": "2026-11-30", "tuesday": "2026-12-01", "wednesday": "2026-12-02",
    "thursday": "2026-12-03", "friday": "2026-12-04", "saturday": "2026-12-05",
}
TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})")
FIRST_PROGRAMME_PAGE = 12  # 1-based; pages before are the abbreviated overview


# ---------------------------------------------------------------- helpers
def is_teal(c):
    return isinstance(c, (tuple, list)) and len(c) == 3 and c[0] < 0.3 and c[1] > 0.5 and c[2] > 0.5


def is_brown(c):
    return isinstance(c, (tuple, list)) and len(c) == 3 and c[0] > 0.4 and c[1] < 0.35 and c[2] < 0.2


def cluster(vals, tol=2.0):
    vals = sorted(vals)
    out = []
    for v in vals:
        if out and v - out[-1][-1] <= tol:
            out[-1].append(v)
        else:
            out.append([v])
    return [sum(g) / len(g) for g in out]


def join_lines(lines):
    """Join text lines; a line ending in '-' is glued to the next (hyphenated break)."""
    s = ""
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        if not s:
            s = ln
        elif s.endswith("-") and not s.endswith(" -"):
            s += ln
        else:
            s += " " + ln
    s = re.sub(r"\s+", " ", s).strip()
    s = s.replace(" ,", ",").replace("( ", "(").replace(" )", ")")
    return s


def words_to_lines(words, tol=2.5):
    words = sorted(words, key=lambda w: (round(w["top"]), w["x0"]))
    lines = []
    for w in words:
        if lines and abs(w["top"] - lines[-1][0]["top"]) <= tol:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [" ".join(x["text"] for x in sorted(ln, key=lambda w: w["x0"])) for ln in lines]


def text_of(words):
    return join_lines(words_to_lines(words))


def hhmm(t):
    m = TIME_RE.match(t)
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else None


def slug(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def add_minutes(t, m):
    d = datetime.strptime(t, "%H:%M") + timedelta(minutes=m)
    return d.strftime("%H:%M")


def clean_title(s):
    s = s.strip().rstrip(".").strip()
    return s


# ---------------------------------------------------------------- grid
def page_grid(page):
    """Return vertical and horizontal border segments from thin rects/lines."""
    vs, hs = [], []
    objs = list(page.rects) + [dict(l, width=abs(l["x1"] - l["x0"]), height=abs(l["bottom"] - l["top"])) for l in page.lines]
    for r in objs:
        if r["width"] < 2 and r["height"] > 4:
            vs.append(((r["x0"] + r["x1"]) / 2, r["top"], r["bottom"]))
        elif r["height"] < 2 and r["width"] > 4:
            hs.append(((r["top"] + r["bottom"]) / 2, r["x0"], r["x1"]))
    return vs, hs


def row_bands(hs, x_probe, y_min=60, y_max=560):
    ys = cluster([y for (y, x0, x1) in hs if x0 - 1 <= x_probe <= x1 + 1 and y_min < y < y_max])
    return [(ys[i], ys[i + 1]) for i in range(len(ys) - 1) if ys[i + 1] - ys[i] > 6]


def cell_edges(vs, top, bottom, x_left, x_right):
    """x positions of vertical borders crossing the middle of a band."""
    mid = (top + bottom) / 2
    xs = [x for (x, t, b) in vs if t - 1 <= mid <= b + 1 and x_left - 3 <= x <= x_right + 3]
    return cluster(xs, tol=3)


# ---------------------------------------------------------------- main parse
CODE_RE = re.compile(r"^(RTS|RT|S|O)\s*\d+$")
TYPE_OF = {"RTS": "round_table_symposium", "RT": "round_table", "S": "symposium", "O": "oral"}


def wc(w):
    return ((w["x0"] + w["x1"]) / 2, (w["top"] + w["bottom"]) / 2)


def reading_order(words):
    words = sorted(words, key=lambda w: (round(w["top"]), w["x0"]))
    lines = []
    for w in words:
        if lines and abs(w["top"] - lines[-1][0]["top"]) <= 2.5:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(ln, key=lambda w: w["x0"]) for ln in lines]


def split_cell(words, default_start):
    """Split a cell into talks. Embedded 'HH:MM' at a line start opens a new talk.
    Within a talk: black text before the teal presenter = title, teal = presenter,
    black text after = co-authors."""
    talks = []
    cur = None
    for ln in reading_order(words):
        first = ln[0]["text"]
        if TIME_RE.fullmatch(first) and not is_teal(ln[0]["non_stroking_color"]):
            cur = {"start": hhmm(first), "title": [], "presenter": [], "coauthors": [], "brown": []}
            talks.append(cur)
            ln = ln[1:]
            if not ln:
                continue
        if cur is None:
            cur = {"start": default_start, "title": [], "presenter": [], "coauthors": [], "brown": []}
            talks.append(cur)
        line_parts = {"title": [], "presenter": [], "coauthors": [], "brown": []}
        for w in ln:
            c = w["non_stroking_color"]
            if is_teal(c):
                key = "presenter"
            elif is_brown(c):
                key = "brown"
            elif cur["presenter"] or line_parts["presenter"]:
                key = "coauthors"
            else:
                key = "title"
            line_parts[key].append(w["text"])
        for k, v in line_parts.items():
            if v:
                cur[k].append(" ".join(v))
    out = []
    for t in talks:
        title = join_lines(t["title"])
        if not title and not t["presenter"]:
            continue
        out.append({
            "start": t["start"], "title": title,
            "presenter": join_lines(t["presenter"]),
            "coauthors": join_lines(t["coauthors"]),
            "note": join_lines(t["brown"]),
        })
    return out


def parse():
    pdf = pdfplumber.open(PDF)
    talks, events, posters = [], [], []
    day = None
    col_state = {}            # room -> {"code","title","type"}
    room_cols = []            # [(xa, xb, room)] from the last "Room X" header row

    for pno in range(FIRST_PROGRAMME_PAGE - 1, len(pdf.pages)):
        page = pdf.pages[pno]
        words = page.extract_words(extra_attrs=["size", "non_stroking_color", "fontname"])
        words = [w for w in words if 60 < w["top"] < 560]   # drop page header/footer
        # day header: spaced 18pt letters, can appear mid-page
        bigw = [w for w in page.extract_words(extra_attrs=["size"]) if w["size"] > 16]
        new_day, day_y = None, None
        big = "".join(w["text"] for w in bigw).lower()
        for name, date in DAYS.items():
            if big.startswith(name):
                new_day, day_y = date, min(w["top"] for w in bigw)
        if new_day and day_y < 100 and new_day != day:
            day, col_state = new_day, {}
            new_day = None
        vs, hs = page_grid(page)
        if not vs:
            continue
        bands = row_bands(hs, 50)

        def col_borders(xc):
            return cluster([y for (y, x0, x1) in hs if x0 - 1 <= xc <= x1 + 1 and 60 < y < 560])

        for (top, bottom) in bands:
            if new_day and top > day_y and new_day != day:
                day, col_state = new_day, {}
            edges = cell_edges(vs, top, bottom, 0, page.width)
            if len(edges) < 2:
                continue
            bw = [w for w in words if top - 1 <= wc(w)[1] <= bottom + 1 and edges[0] <= wc(w)[0] <= edges[-1]]
            label = text_of([w for w in bw if wc(w)[0] < edges[1]])
            cells = []
            for i in range(1, len(edges) - 1):
                a, b = edges[i], edges[i + 1]
                cells.append((a, b, [w for w in bw if a <= wc(w)[0] < b]))
            texts = [text_of(c[2]) for c in cells]
            nonempty = [i for i, x in enumerate(texts) if x]
            t = hhmm(label)
            low = label.lower()

            def room_at(x):
                for xa, xb, r in room_cols:
                    if xa - 2 <= x <= xb + 2:
                        return r
                return None

            # room header row
            if nonempty and sum(texts[i].startswith("Room") for i in nonempty) >= max(2, len(nonempty) // 2):
                room_cols = [(a, b, texts[k].split()[-1]) for k, (a, b, _) in enumerate(cells) if texts[k]]
                continue
            # session code row
            if nonempty and all(CODE_RE.match(texts[i]) for i in nonempty) and len(nonempty) >= 2:
                for k in nonempty:
                    a, b, _ = cells[k]
                    r = room_at((a + b) / 2)
                    code = texts[k].replace(" ", "")
                    pre = re.match(r"[A-Z]+", code).group(0)
                    col_state[r] = {"code": code, "title": "Round table" if pre == "RT" else "", "type": TYPE_OF.get(pre, "other")}
                continue
            # session name row
            if not t and ("name" in low or low.startswith("sym")):
                for k in nonempty:
                    a, b, cw = cells[k]
                    r = room_at((a + b) / 2)
                    st = col_state.setdefault(r, {"code": "", "title": "", "type": "other"})
                    st["title"] = text_of(cw)
                continue
            # poster list
            if len(cells) == 2 and any(re.fullmatch(r"P\d-\d+", w["text"]) for w in cells[0][2]):
                ids = sorted([w for w in cells[0][2] if re.fullmatch(r"P\d-\d+", w["text"])], key=lambda w: w["top"])
                tw = cells[1][2]
                for k, idw in enumerate(ids):
                    y0 = idw["top"] - 3
                    y1 = ids[k + 1]["top"] - 3 if k + 1 < len(ids) else bottom + 1
                    pw = [w for w in tw if y0 <= w["top"] < y1]
                    title = text_of([w for w in pw if not is_teal(w["non_stroking_color"])])
                    pres = text_of([w for w in pw if is_teal(w["non_stroking_color"])])
                    posters.append({"id": idw["text"], "session": int(idw["text"][1]), "day": day,
                                    "title": clean_title(title), "presenter": pres})
                continue
            # full-width row: plenary / break / poster session / workshop / social
            if len(nonempty) == 1 and (len(cells) <= 2 or (cells[nonempty[0]][1] - cells[nonempty[0]][0]) > 400):
                if not t:
                    continue
                cw = cells[nonempty[0]][2]
                txt = texts[nonempty[0]]
                teal = [w for w in cw if is_teal(w["non_stroking_color"])]
                sizes = {round(w["size"]) for w in cw}
                ev = {"day": day, "start": t, "title": txt, "kind": "other", "room": "", "speaker": ""}
                m_room = re.search(r"Room\s+([0-9A-Z\-]+)", txt)
                if m_room:
                    ev["room"] = m_room.group(1)
                if 14 in sizes and 12 in sizes:
                    ev["kind"] = "plenary"
                    ev["speaker"] = text_of([w for w in cw if round(w["size"]) == 12])
                    ev["title"] = text_of([w for w in cw if round(w["size"]) == 14])
                elif "workshop" in txt.lower():
                    ev["kind"] = "workshop"
                    ev["speaker"] = text_of(teal)
                    ev["title"] = text_of([w for w in cw if not is_teal(w["non_stroking_color"]) and not is_brown(w["non_stroking_color"])])
                elif re.search(r"poster session", txt, re.I):
                    ev["kind"] = "poster_session"
                    ev["title"] = re.search(r"Poster Session\s*\d", txt, re.I).group(0)
                elif re.search(r"break|lunch", txt, re.I):
                    ev["kind"] = "break"
                elif re.search(r"reception|banquet|conclusion|registration|round table", txt, re.I):
                    ev["kind"] = "social"
                ev["title"] = re.sub(r"\s*Room\s+[0-9A-Z\-]+\s*$", "", ev["title"]).strip()
                events.append(ev)
                continue
            # talk row: read each room column's own cell starting at this band
            if t and room_cols:
                for xa, xb, room in room_cols:
                    xc = (xa + xb) / 2
                    ys = col_borders(xc)
                    starts = [y for y in ys if abs(y - top) <= 3]
                    if not starts:
                        continue  # merged from the row above
                    y0 = starts[0]
                    later = [y for y in ys if y > y0 + 6]
                    y1 = later[0] if later else 560
                    cw = [w for w in words if xa <= wc(w)[0] < xb and y0 <= wc(w)[1] < y1]
                    st = col_state.get(room, {"code": "", "title": "", "type": "other"})
                    for tk in split_cell(cw, t):
                        kind = st["type"]
                        title = tk["title"]
                        if re.match(r"^round\s*table", title, re.I):
                            kind = "round_table"
                            title = re.sub(r"^Round\s*table\s*(Discussion\s*(for)?\s*)?", "", title, flags=re.I).strip() or title
                        talks.append({
                            "day": day, "start": tk["start"], "room": room,
                            "session_code": st["code"], "session_title": st["title"], "session_type": kind,
                            "title": clean_title(title), "presenter": tk["presenter"],
                            "coauthors": tk["coauthors"],
                        })
                continue
            if any(texts):
                print(f"[p{pno+1}] unhandled row label={label!r} cells={len(cells)} texts={[x[:30] for x in texts]}", file=sys.stderr)

    # de-duplicate (a merged cell can be seen from two bands)
    seen, uniq = set(), []
    for x in talks:
        k = (x["day"], x["start"], x["room"], x["title"][:40])
        if k not in seen:
            seen.add(k)
            uniq.append(x)
    # a cell split over a page break: title without presenter, then presenter without title
    uniq.sort(key=lambda x: (x["day"], x["room"], x["start"]))
    merged = []
    for x in uniq:
        prev = merged[-1] if merged else None
        if (prev and not x["title"] and x["presenter"] and not prev["presenter"]
                and prev["day"] == x["day"] and prev["room"] == x["room"]):
            prev["presenter"] = x["presenter"]
            prev["coauthors"] = x["coauthors"]
            continue
        merged.append(x)
    # events: spaced-out letters ("B a n q u e t") and plenary vs social
    for e in events:
        if re.fullmatch(r"(\S ){3,}\S", e["title"]):
            e["title"] = re.sub(r"(?<=\S) (?=\S( |$))", "", e["title"]).replace("  ", " ")
            e["title"] = re.sub(r"\s+", " ", e["title"].replace(" ", "")) if " " not in e["title"].strip() else e["title"]
        if e["kind"] == "plenary" and not e["room"]:
            e["kind"] = "social"
            e["title"], e["room"] = e["speaker"] and e["title"], e["speaker"]
            e["speaker"] = ""
        e["title"] = {"IOUmembersmeeting": "IOU members meeting"}.get(e["title"], e["title"])
        if re.search(r"banquet|meeting", e["title"], re.I) and e["kind"] == "other":
            e["kind"] = "social"
    return merged, events, posters


def finalize(talks, events, posters):
    # end times: next start in same room/day, else next event on that day
    by_day = {}
    for e in events:
        by_day.setdefault(e["day"], []).append(e["start"])
    for x in talks:
        by_day.setdefault(x["day"], []).append(x["start"])
    for k in by_day:
        by_day[k] = sorted(set(by_day[k]))

    talks.sort(key=lambda x: (x["day"], x["start"], ROOMS8.index(x["room"]) if x["room"] in ROOMS8 else 99))
    for x in talks:
        same = sorted({y["start"] for y in talks if y["day"] == x["day"] and y["room"] == x["room"] and y["start"] > x["start"]})
        nxt_any = [s for s in by_day[x["day"]] if s > x["start"]]
        default = 15 if x["session_type"] == "oral" else 30
        if x["session_type"] == "round_table":
            default = 90
        cand = add_minutes(x["start"], default)
        if same and same[0] < cand:
            cand = same[0]
        if nxt_any and nxt_any[0] < cand:
            cand = nxt_any[0]
        x["end"] = cand
        x["id"] = f"{x['day']}_{x['start'].replace(':', '')}_{x['room']}"
        x["presenter_surname"] = surname(x["presenter"])

    # events end = next event/talk-block start
    events.sort(key=lambda e: (e["day"], e["start"]))
    for e in events:
        nxt = [s for s in by_day[e["day"]] if s > e["start"]]
        dur = {"plenary": 60, "break": 30, "poster_session": 180, "workshop": 120, "social": 90}.get(e["kind"], 60)
        end = add_minutes(e["start"], dur)
        if e["kind"] in ("plenary", "break") and nxt and nxt[0] < end:
            end = nxt[0]
        e["end"] = end
        e["id"] = f"{e['day']}_{e['start'].replace(':', '')}_{slug(e['kind'])}"

    # posters: attach session time from poster_session events
    ps = {int(e["title"][-1]): e for e in events if e["kind"] == "poster_session"}
    for p in posters:
        ev = ps.get(p["session"])
        if ev:
            p["day"], p["start"], p["end"] = ev["day"], ev["start"], ev["end"]
        p["presenter_surname"] = surname(p["presenter"])

    # sessions index
    sessions = {}
    for x in talks:
        if not x["session_code"]:
            continue
        key = (x["day"], x["session_code"], x["session_title"])
        s = sessions.setdefault(key, {
            "id": f"{x['day']}_{x['session_code']}_{slug(x['session_title'])[:40]}",
            "code": x["session_code"], "title": x["session_title"], "type": x["session_type"],
            "day": x["day"], "room": x["room"], "start": x["start"], "end": x["end"], "talk_ids": [],
        })
        s["talk_ids"].append(x["id"])
        s["start"] = min(s["start"], x["start"])
        s["end"] = max(s["end"], x["end"])
    for x in talks:
        key = (x["day"], x["session_code"], x["session_title"])
        if key in sessions:
            x["session_id"] = sessions[key]["id"]
    return talks, events, posters, list(sessions.values())


def surname(name):
    first = name.split(",")[0].strip()
    parts = first.split()
    return slug(parts[-1]) if parts else ""


def main():
    talks, events, posters = parse()
    talks, events, posters, sessions = finalize(talks, events, posters)
    data = {
        "meta": {
            "name": "29th International Ornithological Congress",
            "short": "IOC 2026",
            "location": "International Congress Center of Yucatán (CIC), Mérida, Yucatán, México",
            "timezone": "America/Merida",
            "utc_offset": "-06:00",
            "dates": ["2026-11-30", "2026-12-05"],
            "source": PDF.name,
            "generated": datetime.now().isoformat(timespec="seconds"),
            "rooms": ROOMS8,
        },
        "events": events,
        "sessions": sessions,
        "talks": talks,
        "posters": posters,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    from collections import Counter
    print(f"talks={len(talks)} sessions={len(sessions)} events={len(events)} posters={len(posters)}")
    print("talks per day/type:", Counter((t['day'], t['session_type']) for t in talks))
    print("no presenter:", sum(1 for t in talks if not t["presenter"]), " no title:", sum(1 for t in talks if not t["title"]))


if __name__ == "__main__":
    main()
