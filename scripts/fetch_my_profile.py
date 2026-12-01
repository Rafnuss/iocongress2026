#!/usr/bin/env python3
"""Fetch your own publication profile from OpenAlex to seed data/my-profile.json.

    python3 scripts/fetch_my_profile.py --orcid 0000-0002-1825-0097
    python3 scripts/fetch_my_profile.py --openalex A5023888391
    python3 scripts/fetch_my_profile.py --name "Jane Doe" --institution "Cornell"

Prints candidate authors (for --name) or merges topics + recent paper titles into
data/my-profile.json ("papers" and "keywords" fields). Stdlib only. This sends the
name/ORCID you give to api.openalex.org; nothing else leaves your machine.
Set OPENALEX_API_KEY in the environment if OpenAlex asks for a key.
"""
import argparse
import json
import os
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROFILE = ROOT / "data" / "my-profile.json"
API = "https://api.openalex.org"


def get(path, **params):
    if os.environ.get("OPENALEX_API_KEY"):
        params["api_key"] = os.environ["OPENALEX_API_KEY"]
    url = f"{API}{path}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "ioc2026-planner/0.1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--orcid")
    g.add_argument("--openalex")
    g.add_argument("--name")
    ap.add_argument("--institution", default="")
    args = ap.parse_args()

    if args.name:
        res = get("/authors", search=args.name, per_page=10)["results"]
        for a in res:
            inst = ", ".join(i.get("display_name", "") for i in (a.get("last_known_institutions") or []))
            if args.institution and args.institution.lower() not in inst.lower():
                continue
            topics = ", ".join(t["display_name"] for t in (a.get("topics") or [])[:4])
            print(f"{a['id'].split('/')[-1]}  {a['display_name']}  | {inst} | works={a.get('works_count')} | {topics}")
        print("\nRe-run with --openalex <ID> for the right person.")
        return

    aid = f"orcid:{args.orcid}" if args.orcid else args.openalex
    author = get(f"/authors/{aid}")
    short = author["id"].split("/")[-1]
    works = get("/works", filter=f"author.id:{short}", sort="publication_date:desc", per_page=30)["results"]
    topics = [t["display_name"] for t in (author.get("topics") or [])[:12]]
    titles = [w["title"] for w in works if w.get("title")]

    prof = json.loads(PROFILE.read_text()) if PROFILE.exists() else {}
    prof.setdefault("name", author.get("display_name"))
    prof["openalex_id"] = short
    prof["papers"] = titles
    prof["keywords"] = sorted(set(prof.get("keywords", []) + topics))
    PROFILE.parent.mkdir(exist_ok=True)
    PROFILE.write_text(json.dumps(prof, ensure_ascii=False, indent=1))
    print(f"{author['display_name']} ({short}): {len(titles)} recent works, topics: {', '.join(topics[:6])}")
    print(f"updated {PROFILE.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
