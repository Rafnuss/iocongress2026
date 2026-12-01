# IOC 2026 Planner (unofficial)

**Open it: https://raphaelnussbaumer.com/iocongress2026/app/**

A phone-friendly planner for the **29th International Ornithological Congress**, Mérida,
México (30 Nov – 5 Dec 2026). Eight rooms run in parallel; this app helps you pick
talks ahead of time and then tells you, live, which room to be in and what else is on.

- **Now** — what's running in every room, your current talk, your next one and whether
  you need to change rooms.
- **Programme** — every talk by day, in three layouts (by time slot, room × time grid,
  by session), with search and ★ to add talks to your plan.
- **My plan** — your starred talks per day; clashes are flagged so you choose one (the
  other stays as a backup), room changes with no gap are highlighted. Share as a link
  or export to your calendar (.ics).
- **Posters** — all three poster sessions, searchable.
- **✦ Suggest talks for me** — type a few topics you work on (or find yourself on
  [OpenAlex](https://openalex.org) and start from the keywords of your recent papers).
  Your phone ranks every talk and poster by title and abstract and marks the best one
  per time slot with ✦; each talk also lists similar talks and posters. Only the name
  or ORCID you search for is sent to OpenAlex, from your phone; nothing else leaves it.

Works offline once opened, and can be installed to the home screen
(iPhone: Share → Add to Home Screen; Android: ⋮ → Install app).

## Get talks picked for you with Claude

For a closer read than the in-app ✦ suggestions, clone the repo, open it with [Claude Code](https://claude.com/claude-code), and say
something like *"recommend talks for me — I work on …"* (or give your ORCID). Claude
uses the `ioc-recommend` skill: it ranks every talk and poster against your interests
with `scripts/match_talks.py`, reads the abstracts, and writes `data/my-picks.json`.
Then:

```bash
python3 -m http.server 8000
```

Open http://localhost:8000/app/ — suggestions appear marked ✦. To get them on your
phone, `python3 scripts/picks_link.py --app-url <hosted app URL>` prints a link that
loads them. Your profile and picks stay on your machine (git-ignored).

## Data

Machine-readable versions of the official programme and abstract books are in `data/`
(see [CLAUDE.md](CLAUDE.md) for the schema and how to rebuild them from the PDFs).
Parsed automatically: check the official programme at
[iocongress2026.com](https://iocongress2026.com/program/) for last-minute changes.

## Hosting

Static files only. With GitHub Pages (Settings → Pages → deploy from branch, root),
the app is at `https://<user>.github.io/<repo>/app/`.
