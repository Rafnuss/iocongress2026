---
name: ioc-recommend
description: Recommend IOC 2026 (International Ornithological Congress, Mérida) talks and posters for the user from their research profile, and load them into the planner app as suggestions. Use when the user asks which talks to attend, wants a personalised programme, describes their research interests, or gives their ORCID/OpenAlex/name to get picks.
---

# Recommend IOC 2026 talks from a research profile

Goal: a `data/my-picks.json` (and a phone link) with at most one suggested talk per
time slot plus a few posters per poster session, each with a one-line reason the
user will recognise as theirs. The app shows these as "✦ suggested".

The app can also do a quick version itself (✦ Suggest talks for me: topics typed on the
phone, optionally seeded from the user's OpenAlex papers, ranked with BM25 in
`app/app.js`). What Claude adds is reading the abstracts and judging fit, so use this
skill when the user wants that closer read; mention the in-app option if they just
want something fast. Picks loaded from here replace in-app topic suggestions.

## 1. Build the profile (ask, don't guess)

Ask the user, in one message, for whatever they are happy to share:
- what they work on (questions, taxa, regions, methods), in their own words;
- optionally their ORCID, OpenAlex ID, or name + institution to pull their papers;
- people whose talks they don't want to miss;
- topics to avoid; and whether they prefer to stay in one session or hop rooms.

If they give an ORCID / OpenAlex ID / name, say that this sends it to api.openalex.org
and run, after they agree:

```bash
python3 scripts/fetch_my_profile.py --orcid <ORCID>          # or --openalex <ID>
python3 scripts/fetch_my_profile.py --name "<name>" --institution "<inst>"   # lists candidates first
```

Write `data/my-profile.json` (git-ignored) following the schema at the top of
`scripts/match_talks.py`: `summary` (one line, shown in the app), `interests`
(free text), `keywords` (5–15 specific terms, include synonyms: e.g. "geolocator",
"light-level geolocation", "GLS"), `people`, `avoid`, `papers` (titles, optional).

## 2. Rank candidates

```bash
python3 scripts/build_app_data.py        # only if data/joined.json is missing or stale
python3 scripts/match_talks.py --profile data/my-profile.json --top 60
```

This writes `data/candidates.json`: talks/posters ranked by TF-IDF similarity with
matched terms and abstracts. It is a recall step — keyword overlap, not judgement.

## 3. Review like a colleague would

Read the top ~120 candidates in `data/candidates.json` (titles + abstracts) and
choose. Rules:
- one pick per overlapping time slot (talks in other rooms at the same time
  conflict); prefer staying in a session when two options are close;
- always include talks by the people they listed; never pick from `avoid` topics;
- drop false positives (shared words, different topic) and add relevant talks the
  keyword match missed (search `data/joined.json` for synonyms);
- for each poster session (P1, P2, P3) pick up to ~10 posters;
- reason = one short sentence linking the talk to *their* work (e.g. "Uses
  pressure loggers to estimate flight altitude — same approach as your swift work").

Write `data/my-picks.json`:

```json
{
  "profile": {"name": "optional", "summary": "one line"},
  "generated": "ISO timestamp",
  "method": "tf-idf + Claude review",
  "picks": [{"id": "2026-12-01_1000_22-23", "score": 0.82, "reason": "…"}]
}
```

IDs must exist in `data/programme.json` (`talks[].id` or `posters[].id`). Validate:

```bash
python3 -c "import json;p=json.load(open('data/programme.json'));ids={t['id'] for t in p['talks']}|{x['id'] for x in p['posters']};m=json.load(open('data/my-picks.json'));bad=[x['id'] for x in m['picks'] if x['id'] not in ids];print(len(m['picks']),'picks; unknown ids:',bad)"
```

## 4. Hand it over

- Local: `python3 -m http.server 8000` in the repo root, open
  http://localhost:8000/app/ — the app loads `data/my-picks.json` automatically.
- Phone: `python3 scripts/picks_link.py --app-url <hosted app URL>` prints a link;
  opening it on the phone loads the suggestions (stars stay the user's choice).
- Or: in the app, My plan → Import → choose `my-picks.json`.

Finish with a short summary: how many picks per day, the 3–5 must-sees, and any
clashes where two strong options overlap (so they can choose in the app).
