#!/usr/bin/env python3
"""Join data/abstracts.json (+ data/presenters.json if present) onto programme IDs.

Writes data/talk_abstracts.json: {programme_id: {abstract, affiliation, authors,
abstract_id, presenter_profile?}} so the app can show abstracts offline.
Also writes data/joined.json: one record per talk/poster with everything merged,
which is the input for scripts/match_talks.py.

Usage: python3 scripts/build_app_data.py      (stdlib only)
"""
import json
import re
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def surname(name):
    parts = norm((name or "").split(",")[0]).split()
    return parts[-1] if parts else ""


def main():
    prog = json.loads((DATA / "programme.json").read_text())
    abstracts = json.loads((DATA / "abstracts.json").read_text()) if (DATA / "abstracts.json").exists() else []
    presenters = json.loads((DATA / "presenters.json").read_text()) if (DATA / "presenters.json").exists() else []

    by_key, by_title, by_name, by_poster = {}, {}, {}, {}
    for a in abstracts:
        pname = (a.get("presenter") or {}).get("name", "")
        by_key.setdefault((a.get("day"), a.get("start"), surname(pname)), a)
        by_title.setdefault(norm(a.get("title"))[:60], a)
        by_name.setdefault((a.get("day"), norm(pname)), []).append(a)
        if a.get("poster_id"):
            by_poster[a["poster_id"]] = a
    pres_by_name = {}
    for p in presenters:
        pres_by_name[norm(p.get("name"))] = p

    def find(item, is_poster):
        if is_poster:
            return by_poster.get(item["id"])
        a = by_key.get((item["day"], item["start"], surname(item["presenter"])))
        if a:
            return a
        a = by_title.get(norm(item["title"])[:60])
        if a:
            return a
        cands = by_name.get((item["day"], norm(item["presenter"].split(",")[0])), [])
        return cands[0] if len(cands) == 1 else None

    out, joined, n_hit = {}, [], 0
    items = [(t, False) for t in prog["talks"]] + [(p, True) for p in prog["posters"]]
    for item, is_poster in items:
        a = find(item, is_poster)
        rec = {
            "id": item["id"], "kind": "poster" if is_poster else "talk",
            "day": item["day"], "start": item["start"], "end": item.get("end"),
            "room": item.get("room", "Poster area"), "title": item["title"], "presenter": item["presenter"],
            "session_code": item.get("session_code", f"P{item.get('session', '')}"),
            "session_title": item.get("session_title", f"Poster session {item.get('session', '')}"),
            "session_type": item.get("session_type", "poster"),
        }
        if a:
            n_hit += 1
            pname = (a.get("presenter") or {}).get("name") or item["presenter"]
            prof = pres_by_name.get(norm(pname))
            entry = {
                "abstract_id": a.get("id"),
                "abstract": a.get("abstract", ""),
                "affiliation": (a.get("presenter") or {}).get("affiliation", ""),
                "authors": [x.get("name") for x in a.get("authors", []) if x.get("name")],
            }
            if prof and prof.get("match_confidence") in ("high", "medium"):
                entry["presenter_profile"] = {
                    k: prof.get(k) for k in ("openalex_id", "orcid", "research_summary", "works_count", "h_index", "top_topics")
                    if prof.get(k) is not None
                }
            # the app only needs the abstract text; profiles stay in joined.json (for matching)
            out[item["id"]] = {k: v for k, v in entry.items() if k != "presenter_profile"}
            rec.update(entry)
        joined.append(rec)

    (DATA / "talk_abstracts.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    (DATA / "joined.json").write_text(json.dumps(joined, ensure_ascii=False, indent=1))
    print(f"joined {n_hit}/{len(items)} talks+posters -> data/talk_abstracts.json, data/joined.json")


if __name__ == "__main__":
    main()
