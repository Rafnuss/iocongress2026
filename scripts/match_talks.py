#!/usr/bin/env python3
"""Rank IOC 2026 talks and posters against a research profile (stdlib only).

    python3 scripts/match_talks.py --profile data/my-profile.json [--top 80] [--write-picks]

Profile JSON (written by Claude from what you tell it, see CLAUDE.md):
{
  "name": "optional",
  "summary": "one line shown in the app",
  "interests": "free text: what you work on, methods, taxa, regions ...",
  "keywords": ["geolocator", "migration", "pressure"],     # weighted x3
  "people": ["Barbara Helm", "Nussbaumer"],                 # always surfaced
  "avoid": ["poultry"],                                     # down-weighted
  "papers": ["titles of your own papers (optional, e.g. from OpenAlex)"]
}

Outputs:
  data/candidates.json  ranked list with score + matched terms (for Claude to review)
  data/my-picks.json    (with --write-picks) best talk per time slot + top posters,
                        the file the app reads as "suggested" talks.
"""
import argparse
import json
import math
import re
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

STOP = set("""a about above after again against all also am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has have having he her here
hers herself him himself his how i if in into is it its itself just me more most my myself no nor not now of off on
once only or other our ours ourselves out over own same she should so some such than that the their theirs them
themselves then there these they this those through to too under until up very was we were what when where which while
who whom why will with you your yours yourself yourselves using use used based across among within new study studies
show shows shown results result data analysis approach approaches research however here two three one first may
bird birds avian species population populations individuals effects effect role patterns pattern case evidence
whether well different including high low large small across thus found find findings understanding insights
different provide provides suggest suggests potential important increase increased""".split())


def norm(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def stem(w):
    for suf in ("ations", "ation", "ings", "ing", "ies", "ed", "es", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


SURFACE = {}  # stem -> a readable original word


def tokens(text):
    raw = [w for w in re.findall(r"[a-z][a-z\-]{2,}", norm(text)) if w not in STOP]
    words = []
    for w in raw:
        st = stem(w)
        if st in STOP or len(st) <= 2:
            continue
        SURFACE.setdefault(st, w)
        words.append(st)
    return words + [f"{a}_{b}" for a, b in zip(words, words[1:])]


def readable(tok):
    return " ".join(SURFACE.get(x, x) for x in tok.split("_"))


def load_items():
    joined = DATA / "joined.json"
    if not joined.exists():
        raise SystemExit("data/joined.json missing: run  python3 scripts/build_app_data.py  first")
    return json.loads(joined.read_text())


def doc_text(it):
    prof = it.get("presenter_profile") or {}
    topics = " ".join(t.get("name", "") for t in (prof.get("top_topics") or []))
    return {
        "title": it.get("title", ""),
        "session": it.get("session_title", ""),
        "abstract": it.get("abstract", ""),
        "topics": topics + " " + (prof.get("research_summary") or ""),
    }


WEIGHTS = {"title": 3.0, "session": 1.5, "abstract": 1.0, "topics": 0.5}


def token(pid):
    """Compact ID used in app links (must match tokenOf() in app/app.js)."""
    if re.match(r"^P\d", pid):
        return pid
    day, hhmm, room = pid.split("_", 2)
    return f"{day[8:]}{hhmm}{room.replace('-', '')}"


def phone_link(base, ids):
    return f"{base}#suggest={'.'.join(token(i) for i in ids)}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=str(DATA / "my-profile.json"))
    ap.add_argument("--top", type=int, default=50)
    ap.add_argument("--app-url", default="http://localhost:8000/app/", help="base URL of the app, for the phone link")
    ap.add_argument("--write-picks", action="store_true")
    ap.add_argument("--posters", type=int, default=15, help="number of posters per poster session to suggest")
    args = ap.parse_args()

    profile = json.loads(Path(args.profile).read_text())
    items = load_items()

    # document vectors (weighted tf), idf over all items
    docs = []
    df = Counter()
    for it in items:
        tf = Counter()
        for field, txt in doc_text(it).items():
            for tok in tokens(txt):
                tf[tok] += WEIGHTS[field]
        docs.append(tf)
        df.update(set(tf))
    n = len(docs)
    idf = {t: math.log((n + 1) / (c + 1)) + 1 for t, c in df.items()}

    q = Counter()
    for tok in tokens(profile.get("interests", "")):
        q[tok] += 1
    for tok in tokens(" ".join(profile.get("papers", []))):
        q[tok] += 0.5
    for kw in profile.get("keywords", []):
        for tok in tokens(kw):
            q[tok] += 3
    avoid = Counter()
    for kw in profile.get("avoid", []):
        for tok in tokens(kw):
            avoid[tok] += 1

    def vec(tf):
        v = {t: (1 + math.log(c)) * idf.get(t, 1.0) for t, c in tf.items() if c > 0}
        nrm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {t: x / nrm for t, x in v.items()}

    qv = vec(q)
    people = [norm(p) for p in profile.get("people", [])]
    ranked = []
    for it, tf in zip(items, docs):
        dv = vec(tf)
        contrib = {t: qv[t] * dv[t] for t in qv if t in dv}
        score = sum(contrib.values())
        score -= 0.5 * sum(dv.get(t, 0) for t in avoid)
        who = norm(it.get("presenter", "") + " " + " ".join(it.get("authors", []) or []))
        person_hit = [p for p in people if p and p in who]
        if person_hit:
            score += 1.0
        terms = [readable(t) for t, _ in sorted(contrib.items(), key=lambda x: -x[1])[:6]]
        ranked.append({
            "id": it["id"], "kind": it["kind"], "score": round(score, 4), "matched_terms": terms, "people": person_hit,
            "day": it["day"], "start": it["start"], "end": it.get("end"), "room": it.get("room"),
            "title": it["title"], "presenter": it["presenter"], "session_title": it.get("session_title"),
            "abstract": (it.get("abstract") or "")[:1200],
        })
    ranked.sort(key=lambda r: -r["score"])
    (DATA / "candidates.json").write_text(json.dumps(ranked[: args.top * 3], ensure_ascii=False, indent=1))
    print(f"wrote data/candidates.json (top {args.top * 3} of {len(ranked)})")
    for r in ranked[:15]:
        print(f"{r['score']:.3f}  {r['day'][5:]} {r['start']} {r['room']:<6} {r['title'][:70]}  [{', '.join(r['matched_terms'][:3])}]")

    if args.write_picks:
        picks = []
        talks = [r for r in ranked if r["kind"] == "talk" and r["score"] > 0]
        cutoff = talks[min(len(talks) - 1, args.top)]["score"] if talks else 0
        taken = []

        def overlap(a, b):
            return a["day"] == b["day"] and a["start"] < b["end"] and b["start"] < a["end"]

        for r in talks:
            if r["score"] < cutoff and not r["people"]:
                continue
            if any(overlap(r, t) for t in taken):
                continue
            taken.append(r)
            why = ("presenter you follow; " if r["people"] else "") + "matches: " + ", ".join(r["matched_terms"][:4])
            picks.append({"id": r["id"], "score": r["score"], "reason": why})
        for sess in ("P1", "P2", "P3"):
            ps = [r for r in ranked if r["kind"] == "poster" and r["id"].startswith(sess + "-") and r["score"] > 0][: args.posters]
            picks += [{"id": r["id"], "score": r["score"], "reason": "matches: " + ", ".join(r["matched_terms"][:4])} for r in ps]
        out = {
            "profile": {"name": profile.get("name"), "summary": profile.get("summary") or profile.get("interests", "")[:160]},
            "generated": datetime.now().isoformat(timespec="seconds"),
            "method": "tf-idf match (scripts/match_talks.py)",
            "picks": picks,
        }
        (DATA / "my-picks.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
        print(f"wrote data/my-picks.json with {len(picks)} picks")
        print("phone link:", phone_link(args.app_url, [p["id"] for p in picks]))


if __name__ == "__main__":
    main()
