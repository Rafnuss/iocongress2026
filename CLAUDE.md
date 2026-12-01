# IOC 2026 planner — notes for Claude

Unofficial planner for the 29th International Ornithological Congress (Mérida, México,
30 Nov – 5 Dec 2026, timezone America/Merida, UTC−6, no DST). Static PWA in `app/`,
machine-readable programme in `data/`, built from the official PDFs at the repo root.

## When a user asks for talk recommendations
Use the `ioc-recommend` skill (`.claude/skills/ioc-recommend/SKILL.md`). Personal files
(`data/my-profile.json`, `data/my-picks.json`, `data/candidates.json`) are git-ignored;
never commit them. Ask before sending a user's name/ORCID to OpenAlex.

## Data files (all UTF-8 JSON)
- `data/programme.json` — the grid: `events` (plenaries, breaks, poster sessions,
  workshops, socials), `sessions`, `talks`, `posters`. Talk IDs are
  `YYYY-MM-DD_HHMM_ROOM` (e.g. `2026-12-01_1000_22-23`); poster IDs `P1-04`.
  Rooms: 22-23, 21A, 21B, 25A, 25B, 26A, 26B, 27A. Built by `scripts/parse_programme.py`.
- `data/abstracts.json` — every abstract from the 3 abstract books (authors,
  affiliations, text). Built by `scripts/extract_abstracts.py`.
- `data/presenters.json` — presenter research profiles from OpenAlex (if present).
  Built by `scripts/fetch_scholar.py`. Low-confidence matches are flagged; don't treat
  them as facts.
- `data/joined.json` / `data/talk_abstracts.json` — programme + abstracts + presenter
  profiles merged on programme IDs. Built by `scripts/build_app_data.py`.

## Rebuild
```bash
pip install pdfplumber                      # only for the PDF parsers
python3 scripts/parse_programme.py          # PDF grid -> data/programme.json
python3 scripts/extract_abstracts.py        # abstract books -> data/abstracts.json
python3 scripts/build_app_data.py           # join -> data/joined.json, data/talk_abstracts.json
```
Known gaps: 2 talks have no presenter in the PDF grid (presenter not coloured), a few
evening round tables have no abstract; see `data/abstracts_issues.md`.

## App
Vanilla JS, no build step. `python3 -m http.server 8000` at the repo root, open
`/app/`. It fetches `../data/programme.json`, plus optional `../data/talk_abstracts.json`
and `../data/my-picks.json`. State (stars, conflict choices, ✦ suggestion topics) is in localStorage.
In-app suggestions ("✦ Suggest talks for me") run on the phone: BM25 over titles, session
titles and abstracts (`rankByTopics` in `app.js`); the optional OpenAlex lookup calls only
free endpoints plus one works list (1 credit) from the user's browser, never with a key.
For every app change, bump the `?v=` number on the two asset lines in `app/index.html`: the
live domain is behind Cloudflare, which caches JS/CSS for 4 h (HTML and JSON refresh within
10 min). `app.js` and `sw.js` read the release number from that query string.
