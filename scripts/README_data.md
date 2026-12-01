# Data pipeline: abstracts and presenter profiles

Two scripts turn the IOC 2026 abstract books into machine-readable data for planning and
interest matching.

| Script | Input | Output |
|---|---|---|
| `scripts/extract_abstracts.py` | the three `Abstracts-Book-*.pdf` at the repo root | `data/abstracts.json`, `data/abstracts_issues.md` |
| `scripts/fetch_scholar.py` | `data/abstracts.json` | `data/presenters.json`, cache in `data/scholar_cache/` |

## Re-running

```bash
python3 -m venv .venv && .venv/bin/pip install pdfplumber   # once
.venv/bin/python scripts/extract_abstracts.py                # ~70 s
python3 scripts/fetch_scholar.py                             # stdlib only; ~15 min cold, ~20 s from cache
python3 scripts/fetch_scholar.py --search-fallback           # also pay for full-text author search (see below)
python3 scripts/fetch_scholar.py --offline                   # rebuild from the cache, no network
```

The script runs 4 lookups in parallel, all sharing one rate limit of 4 requests per second.

`fetch_scholar.py` caches every raw API response under `data/scholar_cache/` as one gzipped JSON per
request, about 26 MB for the full programme. A second run makes no network calls and costs nothing. Delete a cache file to refresh
that one lookup.

### OpenAlex budget

OpenAlex now meters its API. Without a key, all requests from one IP address share a free budget
of $0.10 per day (1000 credits). In this pipeline:

| Call | Cost |
|---|---|
| `/autocomplete/authors` | free |
| `/authors/<id>` | free |
| `/works?filter=author.id:…` | 1 credit |
| `/authors?search=` | 10 credits (optional fallback only) |

A full cold run uses about 450 credits: one works call per matched presenter, plus two more for
authors with over 200 works. The script stops paying when fewer than 100 credits are left, so other
tools on the same network keep some budget. Profiles are still written, but matched ones without works
get "works not fetched" at the end of `match_reason`. Re-run the next day to fill them in from where
the cache left off.

**Search fallback.** Autocomplete is a prefix search, so it misses profiles whose name has extra
middle names or initials ("Julia Clarke" vs "Julia A. Clarke"). For presenters still below medium,
the script then runs a full-text author search, using first + last name.
* This costs 10 credits per presenter, about 2,000 for the whole programme.
* It runs automatically when `OPENALEX_API_KEY` is set, or with `--search-fallback`.
* Otherwise, searches already in the cache are still used.

A free personal key raises the budget to $1 per day. Create it at
https://openalex.org/settings/api, then export it as `OPENALEX_API_KEY` (for example in
`~/.secrets.env`). The script adds the key to OpenAlex requests and never writes it to the cache.

Affiliations are resolved with the free ROR affiliation matcher (`api.ror.org`). No personal data
is sent: only presenter names and affiliations, which are public conference data. The client sends
a generic User-Agent.

## `data/abstracts.json`

A list with one object per talk, poster or session introduction, in book order.

| field | type | notes |
|---|---|---|
| `id` | str | posters: `poster_id` (`P1-04`); others: `{day}_{HHMM}_{slug(presenter surname)}` (e.g. `2026-12-01_1000_nussbaumer`), with `-2`, `-3` … added on clashes. Surname = last name token plus preceding particles (`van-doren`, `del-rio`); for Spanish double surnames it is the *last* token. |
| `book` | int | 1 plenaries and symposia; 2 workshops, round tables and oral sessions; 3 posters |
| `type` | str | `plenary`, `symposium_talk`, `symposium_intro`, `oral`, `round_table`, `workshop`, `poster` |
| `session_code` | str\|null | `S 01`, `O 05a`, `RTS 1`, `W1`, `P1` (extra field, handy for joining with the programme) |
| `session_title` | str\|null | full session header, e.g. `S 01: Frontiers in Ornithology: Emerging Methods and Technologies` |
| `topic_line` | str\|null | a topic printed under the title (rare, e.g. "Biogeography") |
| `title` | str | talk or poster title (ligatures repaired, line-wraps joined) |
| `presenter` | {name, affiliation} | first author line of the entry, i.e. the presenting author |
| `authors` | [{name, affiliation, is_presenter}] | presenter first, then the co-authors in printed order |
| `abstract` | str | abstract text; paragraphs separated by `\n\n`; reference lists kept |
| `day` | `YYYY-MM-DD` | workshops `2026-11-30`, everything else `2026-12-01` … `2026-12-05` |
| `start` | `HH:MM` | posters: the poster-session start (17:00) |
| `room` | str\|null | e.g. `22-23`, `21A`, `25B`; null for posters |
| `poster_id` | str\|null | posters only |
| `page` | int | printed page number in the book (books 2 and 3 continue the numbering of book 1) |

Counts (2026-12-01): 620 entries.

| type | count |
|---|---|
| plenary | 10 |
| symposium talk | 167 |
| oral | 271 |
| round table | 9 |
| symposium intro | 2 |
| workshop | 2 |
| poster | 159 |

These match the number of date lines and poster IDs in the PDFs exactly. `data/abstracts_issues.md`
lists the entries that need a look.

### How the extractor works

* It works line by line with pdfplumber and classifies each line from its typography:
  * 10 pt date line (`Tuesday December 1. 10:00hrs[. R 22-23]`, typos included)
  * 10.6 pt poster ID
  * bold 13.9 pt black title
  * bold 13.9 pt brown or grey session header (`S 01:`, `O 05a:`, `RTS 1:`), followed by a `Room …` line
  * bold 12 pt blue presenter
  * centred or coloured affiliation and co-author lines
  * black, justified abstract text
* Co-author lines are `Name, Affiliation`. The name is usually printed in a different colour from the
  affiliation. When it isn't, a name-shape heuristic (capitalised tokens, no institution words) decides.
* The ff ligature is broken in the PDFs. Depending on the book and font it shows up as `^`, `X`,
  `a`, `I`, `U` or `@`, but it keeps the ff glyph width (0.603 em regular, 0.67 em bold, 0.577 em
  italic). The extractor repairs it per character from that width. `ﬁ` and `ﬂ` are normalised to fi and fl.

## `data/presenters.json`

A list with one object per unique presenter, keyed on the accent-folded, lower-cased name.

| field | type | notes |
|---|---|---|
| `name`, `name_normalized`, `affiliation` | str | as printed in the abstract book; `name_normalized` is accent-folded and lower-case |
| `abstract_ids` | [str] | ids in `abstracts.json` presented by this person |
| `openalex_id`, `orcid` | str\|null | set only for `high` or `medium` matches |
| `match_confidence` | `high`\|`medium`\|`low`\|`none` | see below |
| `match_reason` | str | the chosen candidate with its evidence (name, institution, biology and bird topic shares), plus other candidates or split profiles |
| `works_count`, `cited_by_count`, `h_index`, `first_pub_year` | int\|null | from OpenAlex |
| `last_known_institution`, `country` | str\|null | OpenAlex last known institution(s) and ISO country code |
| `top_topics` | [{name, count}] | the author's top 10 OpenAlex topics with their work counts |
| `top_keywords` | [str] | the most frequent work keywords, from up to 200 most recent works |
| `recent_works` | [{title, year, doi, venue}] | the 10 most recent works (articles, chapters, preprints and the like; no datasets) |
| `top_cited_works` | [{title, year, doi, cited_by}] | the 5 most cited works |
| `research_summary` | str | 2–3 sentences generated by a deterministic template (see below) |

### Matching and confidence

For each presenter, the script:

1. Gets candidates from `/autocomplete/authors` (free), querying the full name, first + last name and
   the surname alone. Autocomplete is a prefix search, so the surname query is what catches middle
   names and nicknames. If no candidate reaches medium, it adds a paid full-text `search` (see above).
2. Keeps candidates whose name is compatible:
   * the candidate's family name is one of the presenter's names
   * same first name or initial
   * accents and Unicode hyphens ignored; swapped East-Asian order allowed

   So "Arturo Peralta Jiménez" does not match "Arturo Jiménez-Sánchez".
3. Fetches each kept candidate's record (free) and scores it on:
   * **institution**: the abstract affiliation is resolved to ROR ids and compared with the ROR ids
     of every institution in the candidate's OpenAlex history (1.0, or 0.85 if the match is before 2018).
     Otherwise, significant-word overlap with institution names counts 0.7–0.8. Generic words such as
     "life", "biological" or "station" don't count. Same country only counts 0.2.
   * **topics**: the share of the candidate's topic counts in organismal-biology subfields (`bio`:
     ecology, evolution and systematics, genetics, zoology, physiology, parasitology, behavioural
     neuroscience and the like; not biochemistry or materials), and in bird-related topics (`bird`).
4. Assigns a confidence. A ROR match scores ≥ 0.85; a match on institution-name words scores 0.7–0.8.

| confidence | rule | profile filled? |
|---|---|---|
| high | ROR institution match and (biology or bird topics, or a brand-new profile with ≤ 3 works); or a name-word institution match plus bird topics | yes |
| medium | ROR match with some biology (≥ 0.2) or bird signal; or a name-word institution match with biology ≥ 0.4; or bird-topic share ≥ 0.1 with no competing bird-topic homonym; or a rare name (≤ 2 compatible profiles) at the right institution (ROR) | yes |
| low | biology or bird fit, but no institution evidence or ambiguous between homonyms | no; the candidate is described in `match_reason` |
| none | no name-compatible candidate, or no biology or institution signal | no |

Swapped-order names ("Yan Hao" vs "Hao Yan") need bird topics.

When several profiles qualify, which happens because OpenAlex often splits one person across profiles, the
script picks the one with a ROR institution match, then bird topics, then the most works (so the
328-work profile wins over a 1-work duplicate). The others are listed in `match_reason`.

### research_summary template

The template draws on the top 3 OpenAlex topics and on keyword dictionaries for:

* methods: genomics, tracking, acoustics, citizen science, modelling, field work, physiology and others
* bird groups
* regions
* applied versus fundamental vocabulary

The dictionaries are matched against the presenter's work titles, keywords and IOC abstract, with the
abstract weighted ×2. Output format:

> *Name (institution) publishes mainly on X, Y and Z (N publications since YEAR, h-index H).
> Approach: …; focal taxa: …; regions: …; orientation: …. At IOC 2026: "title".*

Unmatched presenters get the same second and third sentences, built from their IOC abstract only.

### Results (2026-12-01)

616 unique presenters, covering all 620 abstracts. The run used the free API key and the search
fallback for every presenter below medium.

| confidence | presenters |
|---|---|
| high | 377 (61.2%) |
| medium | 69 (11.2%) |
| low | 72 (11.7%) |
| none | 98 (15.9%) |

That makes 72.4% high or medium.

Spot checks:
* All plenary speakers match the right profile (Helm, Tobias, Mouritsen, Rheindt, Osipova, Shankar, Lei,
  Küpper, Santiago-Alarcon), as do Van Doren, Rico-Guevara, Kirschel and Julia A. Clarke.
* Rejected wrong candidates include:
  * a DNA-nanotechnology "Hao Yan" for Yan Hao
  * a 962-work merged "Yong Wang" profile
  * "Diana Milena Torres Novoa" for Diana Flora Padron Novoa

## Known gaps

* OpenAlex coverage is weak for early-career researchers, Latin American theses and grey literature.
  Many of these presenters end up `none` or `low` and only have an abstract-based summary.
* Profiles are built from up to the 200 most recent works. For authors with more than 200 works,
  top-cited works and the first publication year come from separate calls.
* Topic and keyword vocabularies are OpenAlex's own, so they're coarse.
* The keyword dictionaries behind `research_summary` are heuristic. Bird groups and regions come from
  word matches in titles, so for prolific authors they reflect their whole career, not only the IOC
  talk.
* Semantic Scholar (an optional fallback) is not used. Its keyless API is heavily rate-limited, and
  its author profiles have no affiliations to disambiguate with.
