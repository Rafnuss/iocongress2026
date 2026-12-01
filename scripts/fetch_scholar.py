#!/usr/bin/env python3
"""Build research profiles for every IOC 2026 presenter from OpenAlex.

Input : data/abstracts.json            (from scripts/extract_abstracts.py)
Output: data/presenters.json           one profile per unique presenter
Cache : data/scholar_cache/            raw API responses (gzipped JSON); re-runs are free and offline

Lookup per presenter (OpenAlex REST API, plain HTTP, generic User-Agent):
  1. /autocomplete/authors?q=<name>     candidates                         (free)
  2. /authors/<id>                      affiliations (+ROR), topics, h-index (free)
  3. ROR affiliation matcher            presenter affiliation -> ROR ids     (free, api.ror.org)
  4. score candidates on name, institution (ROR / name overlap / country) and
     topic profile (biology / bird topics); never guess: ambiguous -> low/none
  5. /works?filter=author.id:<id>       recent + most cited works, keywords (1 credit)
     only for high/medium matches

OpenAlex budget: without an API key all requests from one IP share a daily budget of
$0.10 (= 1000 credits); a filtered list costs 1 credit, a search 10, autocomplete and
single-record lookups are free.  This script only pays for step 5 and stops paying when
the budget runs low (profiles are then written without works; re-run the next day and
the cache fills the gaps).  With a free key (https://openalex.org/settings/api) set
OPENALEX_API_KEY in the environment for $1/day.

research_summary is generated deterministically from topics, work titles, keywords and
the IOC abstract (no LLM).

Usage: python scripts/fetch_scholar.py [--offline] [--limit N] [--refresh-works]
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
CACHE = DATA / "scholar_cache"
OPENALEX = "https://api.openalex.org"
ROR = "https://api.ror.org/v2/organizations"
USER_AGENT = "ioc2026-programme-planner/0.1 (python-urllib)"
MIN_INTERVAL = 0.25          # seconds between request starts, all workers together (<= 4 req/s)
WORKERS = 4                  # presenters looked up in parallel (requests are latency-bound)
BUDGET_RESERVE = 100         # stop paid OpenAlex calls below this many credits (leave room for other tools on this IP)
WORK_TYPES = {"article", "book", "book-chapter", "preprint", "review", "letter", "dissertation", "report",
              "editorial", "other"}


# --------------------------------------------------------------------------- HTTP + cache

class BudgetExhausted(Exception):
    pass


class Http:
    def __init__(self, offline: bool = False):
        self.offline = offline
        self.last = 0.0
        self.lock = threading.Lock()
        self.credits_remaining: int | None = None
        self.n_net = 0
        self.n_cache = 0
        self.api_key = os.environ.get("OPENALEX_API_KEY") or None

    def _cache_path(self, kind: str, key: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", key)[:80]
        h = hashlib.sha1(key.encode()).hexdigest()[:10]
        return CACHE / kind / f"{safe}_{h}.json.gz"

    def get(self, kind: str, url: str, params: dict, paid: bool = False, cache_key: str | None = None,
            cache_only: bool = False):
        """GET url?params with an on-disk cache keyed on (url, params) without the API key."""
        key = cache_key or (url + "?" + urllib.parse.urlencode(sorted(params.items())))
        path = self._cache_path(kind, key)
        if path.exists():
            self.n_cache += 1
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                return json.load(fh)
        if self.offline or cache_only:
            return None
        if paid and self.credits_remaining is not None and self.credits_remaining < BUDGET_RESERVE \
                and not self.api_key:
            raise BudgetExhausted(f"{self.credits_remaining} credits left")
        q = dict(params)
        if self.api_key and url.startswith(OPENALEX):
            q["api_key"] = self.api_key
        full = url + ("?" + urllib.parse.urlencode(q) if q else "")
        for attempt in range(4):
            with self.lock:                       # global rate limit across worker threads
                wait = self.last + MIN_INTERVAL - time.time()
                if wait > 0:
                    time.sleep(wait)
                self.last = time.time()
            req = urllib.request.Request(full, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    body = r.read().decode("utf-8")
                    rem = r.headers.get("x-ratelimit-remaining")
                    if rem is not None and url.startswith(OPENALEX):
                        try:
                            self.credits_remaining = int(float(rem))
                        except ValueError:
                            pass
                self.n_net += 1
                data = json.loads(body)
                if isinstance(data, dict) and isinstance(data.get("meta"), dict):
                    data["meta"].pop("notice", None)          # boilerplate, not data
                path.parent.mkdir(parents=True, exist_ok=True)
                tmp = path.with_name(path.name + f".{threading.get_ident()}.tmp")
                with gzip.open(tmp, "wt", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False)
                tmp.replace(path)                     # atomic: no half-written cache files
                return data
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with gzip.open(path, "wt", encoding="utf-8") as fh:
                        fh.write("null")
                    return None
                if e.code == 429:
                    msg = e.read().decode("utf-8", "replace")[:300]
                    if url.startswith(OPENALEX) and ("budget" in msg.lower() or "credit" in msg.lower()):
                        raise BudgetExhausted(msg)
                    time.sleep(min(60, float(e.headers.get("Retry-After") or 5 * (attempt + 1))))
                    continue
                if e.code >= 500:
                    time.sleep(3 * (attempt + 1))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError):
                time.sleep(3 * (attempt + 1))
        return None


# --------------------------------------------------------------------------- text helpers

def fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return s.replace("ø", "o").replace("Ø", "O").replace("ł", "l").replace("Ł", "L").replace("ß", "ss") \
        .replace("æ", "ae").replace("đ", "d").replace("ı", "i")


def norm_name(s: str) -> str:
    s = re.sub(r"[\u2010-\u2015\u2212]", "-", s or "")       # unicode hyphens/dashes
    s = fold(s).lower()
    s = re.sub(r"[.,'’`]", " ", s)
    s = re.sub(r"[^a-z\- ]", "", s)
    return re.sub(r"\s+", " ", s).strip()


def name_tokens(s: str) -> list[str]:
    return [t for t in re.split(r"[\s\-]+", norm_name(s)) if t]


PARTICLES = {"de", "da", "del", "della", "der", "den", "di", "do", "dos", "das", "du", "van", "von", "y", "e",
             "la", "le", "ter", "ten", "zu", "st", "mc", "bin"}


def name_score(presenter: str, candidate: str) -> float:
    """1.0 identical; 0.9 first+last; 0.85 reversed order; 0.75 initial+last; 0 otherwise."""
    p = [t for t in name_tokens(presenter) if t not in PARTICLES]
    c = [t for t in name_tokens(candidate) if t not in PARTICLES]
    if not p or not c:
        return 0.0
    if p == c:
        return 1.0
    while len(p) > 2 and len(p[-1]) == 1:          # trailing initials ("Alex Jacob S.S.")
        p = p[:-1]
    if len(p[-1]) < 2:
        return 0.0
    while len(c) > 2 and c[-1] in {"jr", "sr", "ii", "iii", "iv"}:
        c = c[:-1]
    # East-Asian order swapped: "Zhang Dezhi" vs "Dezhi Zhang"
    if len(p) >= 2 and len(c) >= 2 and p[0] == c[-1] and p[-1] == c[0]:
        return 0.85
    # the candidate's family name (last token) must be one of the presenter's names:
    # "Arturo Peralta Jiménez" is not "Arturo Jiménez-Sánchez"
    if c[-1] not in set(p):
        return 0.0
    # both names carry spelled-out middle names and none agree: different people
    # ("Diana Flora Padron Novoa" vs "Diana Milena Torres Novoa")
    pm = {t for t in p[1:-1] if len(t) > 1}
    cm = {t for t in c[1:-1] if len(t) > 1}
    if pm and cm and not (pm & cm):
        return 0.0
    surnames = {p[-1]}
    if len(p) >= 3 and len(p[-2]) > 1:
        surnames.add(p[-2])        # Spanish double surname / middle names
    first = p[0]
    cset = set(c)
    if surnames & cset:
        # first-name compatibility with candidate's first token
        cf = c[0] if c[0] not in surnames or len(c) == 1 else (c[1] if len(c) > 1 else c[0])
        if cf == first or (len(first) > 1 and first in cset - surnames):
            return 0.9
        if cf[0] == first[0] and (len(cf) == 1 or len(first) == 1):
            return 0.75
        # compound first names "Jean-Yves" vs "Jean Yves"/"J.-Y."
        if cf[0] == first[0] and (cf.startswith(first) or first.startswith(cf)):
            return 0.8
    # East-Asian order swapped: "Zhang Dezhi" vs "Dezhi Zhang"
    if len(p) >= 2 and len(c) >= 2 and p[0] == c[-1] and p[-1] == c[0]:
        return 0.85
    return 0.0


STOP_INST = set("""of the and for de del la las los el des du der und für et e y a an at in on da do dos das di
university universidad universidade universite universitat universita univ college institute institut instituto
istituto school department departamento dept faculty facultad faculte center centre centro national nacional
research science sciences ciencias laboratory laboratorio lab group grupo""".split())


# words shared by many unrelated institutions: overlap on these alone is not evidence
GENERIC_INST = set("""life biological biology health disease diseases control prevention key southern northern eastern
western central station natural history museum environmental ecology state agricultural technology medical graduate
studies conservation wildlife resources academy chinese normal forestry marine ocean applied polytechnic federal
technical open public city international global biodiversity evolution zoological botanical garden society
foundation medicine hospital clinical engineering animal plant agriculture fisheries environment bird birds avian
ornithology ornithological observatory zoology systematics genetics genomics molecular cell sustainable
""".split())


def inst_tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z]{3,}", fold(s).lower()) if t not in STOP_INST}


# --------------------------------------------------------------------------- vocabularies for summaries

# OpenAlex topic subfields of organismal biology (whole-field matching let e.g. DNA nanotechnology count
# as "biology"); measured on the matched presenters these cover >90% of their topic counts
ORG_SUBFIELDS = {"Ecology", "Ecology, Evolution, Behavior and Systematics", "Genetics", "Ecological Modeling",
                 "Paleontology", "Parasitology", "Insect Science", "Nature and Landscape Conservation",
                 "Endocrine and Autonomic Systems", "Anatomy", "Global and Planetary Change", "Physiology",
                 "Physiology (medical)", "Animal Science and Zoology", "Behavioral Neuroscience",
                 "Cognitive Neuroscience", "Sensory Systems", "Experimental and Cognitive Psychology",
                 "Developmental Biology", "Virology", "Plant Science", "Aquatic Science", "Oceanography",
                 "Management, Monitoring, Policy and Law", "Small Animals", "Food Animals", "Forestry",
                 "Agronomy and Crop Science", "Soil Science", "Health, Toxicology and Mutagenesis",
                 "Infectious Diseases", "Immunology", "Evolutionary Biology", "Zoology"}
AVIAN_RE = re.compile(r"avian|bird|ornith|seabird|songbird|raptor|parrot|owl|penguin|passerine|waterfowl|"
                      r"shorebird|hummingbird|poultry", re.I)

METHODS = {
    "genomics/genetics": r"genom|genetic|phylogenom|sequenc|\bdna\b|\bsnps?\b|transcriptom|\bgenes?\b|microsatell|"
                         r"\bmtdna\b|ultraconserved|population genetic|gene flow|introgress",
    "phylogenetics/systematics": r"phylogen|systematic|taxonom|species delimitation|new species|clade",
    "tracking/telemetry": r"tracking|\bgps\b|geolocat|telemetr|tagg|\bmotus\b|radio-?track|accelerom|biologg|"
                          r"satellite transmit|movement ecology",
    "acoustics/bioacoustics": r"acoustic|\bsongs?\b|vocali|\bsounds?\b|birdnet|soundscape|\bcalls?\b|syrinx",
    "radar/remote sensing": r"radar|remote sensing|satellite imag|lidar|ndvi|landsat",
    "citizen science": r"citizen|community science|ebird|volunteer|atlas|breeding bird survey|christmas bird",
    "statistical/ecological modelling": r"model|bayesian|occupancy|species distribution|simulation|"
                                        r"machine learning|deep learning|integrated population",
    "field surveys/monitoring": r"survey|monitoring|point count|transect|census|mist-?net|banding|ringing|"
                                r"capture-recapture|mark-recapture",
    "nest/breeding studies": r"\bnests?\b|nestling|clutch|breeding success|reproductive success|incubat|brood",
    "physiology/endocrinology": r"physiolog|metabol|hormon|endocrin|corticosterone|testosterone|thermoregul|"
                                r"energetic|oxidative|immun",
    "experiments/behaviour": r"experiment|behavio|cognit|personality|playback",
    "morphology/museum collections": r"morpholog|museum|specimen|plumage|feather|skeleton|fossil|paleont",
    "disease/parasitology": r"parasit|malaria|plasmodium|haemosporid|pathogen|virus|disease|infection",
    "stable isotopes/diet": r"isotop|diet|trophic|foraging|stomach|fecal|dna metabarcod",
}
TAXA = {   # every alternative is anchored at a word start: "crow" must not hit "White-crowned"
    "hummingbirds": r"\b(hummingbird|trochil)",
    "seabirds": r"\b(seabird|albatross|petrel|shearwater|puffin|gannet|boob(y|ies)|terns?\b|gulls?\b|penguin|alcid|"
                r"murres?\b|cormorant|procellari|sulid)",
    "shorebirds": r"\b(shorebird|wader|sandpiper|plover|godwit|curlew|knots?\b|calidris|oystercatcher|charadri)",
    "raptors": r"\b(raptor|hawks?\b|eagles?\b|falcons?\b|kestrel|vulture|osprey|kites?\b|accipitr|buzzard|harrier)",
    "owls": r"\b(owls?\b|strigi)",
    "parrots": r"\b(parrot|macaw|amazona\b|psittac|parakeet|cockatoo)",
    "waterfowl": r"\b(waterfowl|ducks?\b|goose|geese|swans?\b|anatid|eiders?\b|teal\b)",
    "songbirds/passerines": r"\b(songbird|passerin|warbler|sparrow|finch|thrush|flycatcher|swallow|tits?\b|"
                            r"chickadee|wrens?\b|bunting|larks?\b|starling|oscine|suboscine|manakin|tanager|"
                            r"antbird|ovenbird|blackbird|robins?\b)",
    "corvids": r"\b(corvid|crows?\b|ravens?\b|jays?\b|magpie|nutcracker)",
    "galliforms/poultry": r"\b(chickens?\b|poultry|quails?\b|grouse|pheasant|galliform|turkeys?\b)",
    "pigeons/doves": r"\b(pigeon|doves?\b|columbid|columba\b|columbiform)",
    "woodpeckers": r"\b(woodpecker|picidae)",
    "herons/wading birds": r"\b(heron|egret|ibis|storks?\b|cranes?\b|flamingo)",
    "nightjars/swifts": r"\b(nightjar|whip-poor-will|swifts?\b|nighthawk|caprimulg|apodid)",
    "cuckoos/brood parasites": r"\b(cuckoo|cowbird|brood parasit)",
    "rails": r"\b(rails?\b|crakes?\b|coots?\b|gallinule|rallid)",
    "kingfishers & allies": r"\b(kingfisher|bee-eater|motmot|toucan|hornbill)",
}
REGIONS = {
    "Mexico": r"mexic|yucat|oaxaca|chiapas|sonora|jalisco|veracruz", "Neotropics": r"neotropic|latin america",
    "Central America": r"central america|costa rica|panama|guatemala|honduras|nicaragua|belize|el salvador",
    "Caribbean": r"caribbean|\bcuban?\b|puerto rico|jamaica|hispaniola|bahamas|lesser antilles",
    "Amazonia": r"\bamazon(ia|ian|as)?\b", "Andes": r"\bandes|andean", "Brazil": r"brazil|atlantic forest|cerrado|caatinga",
    "Southern South America": r"argentin|chile|patagoni|uruguay|paraguay|pampas",
    "North America": r"north america|canad|united states|\busa\b|alaska|california|texas|florida|great plains",
    "Arctic": r"\barctic|tundra|greenland|svalbard", "Antarctica/Southern Ocean": r"antarctic|southern ocean",
    "Europe": r"europe|german|france|spain|\bital(y|ian)|britain|\buk\b|sweden|norw|finland|poland|netherlands|"
              r"switzerland|portugal|iberia|scandinav", "Africa": r"africa|kenya|tanzania|nigeria|ghana|madagascar|"
              r"ethiopia|uganda|cameroon|senegal|sahara|sahel", "Asia": r"\basia|china|chinese|\bindia\b|japan|korea|"
              r"himalaya|tibet|siberia|mongolia|kazakh", "Southeast Asia": r"southeast asia|indonesia|malaysia|"
              r"borneo|philippin|vietnam|thailand|singapore|wallacea|sulawesi|new guinea",
    "Australasia/Pacific": r"australia|new zealand|pacific|hawai|melanesia|polynesia|oceania",
    "Mediterranean": r"mediterran", "Islands": r"\bisland",
}
# Geographic adjectives inside bird common names ("Japanese quail", "Arctic tern") are not study regions.
BIRD_WORD = (r"(?:quail|starling|robin|blackbird|flycatcher|tern|gull|swift|kestrel|finch|blackcap|nightjar|"
             r"bee-eater|roller|plover|shag|eider|goose|crane|stork|warbler|tit|sparrow|owl|eagle|vulture|jay|"
             r"magpie|crow|cuckoo|hoopoe|wren|thrush|bunting|lark|pipit|wagtail|dipper|kingfisher|woodpecker|"
             r"dove|pigeon|duck|teal|coot|rail|oystercatcher|honeyeater|parrot|ibis|spoonbill|heron|egret|"
             r"penguin|petrel|shearwater|albatross|puffin|cormorant|grebe|loon|nuthatch|shrike|oriole|vireo|"
             r"tanager|grosbeak|cowbird|grackle|redstart|bluebird|chickadee|kinglet|swallow|martin|hummingbird|"
             r"condor|hawk|falcon|harrier|kite|buzzard|osprey|skua|godwit|curlew|sandpiper|knot|bittern|"
             r"flamingo|pelican|frigatebird|booby|gannet|bustard|grouse|pheasant|partridge|ptarmigan|macaw|"
             r"amazon|parakeet|cockatoo|lovebird|mousebird|trogon|toucan|barbet|hornbill|sunbird|weaver|"
             r"waxbill|white-eye|bulbul|babbler|drongo|monarch|fantail|whistler|pitta|antbird|ovenbird|"
             r"manakin|cotinga|tyrant|kingbird|phoebe|pewee|yellowthroat|ovenbird|catbird|mockingbird|"
             r"thrasher|waxwing|junco|towhee|longspur|bobolink|meadowlark|dickcissel|seedeater|siskin|"
             r"crossbill|bullfinch|serin|canary|linnet|redpoll|goldfinch|greenfinch|chaffinch|brambling)s?")
GEO_ADJ = (r"(?:Japanese|European|Eurasian|African|American|Australian|Indian|Chinese|Siberian|Arctic|"
           r"Pacific|Atlantic|Mediterranean|Caribbean|Mexican|Andean|Amazonian|Asian|Oriental|Canada|"
           r"Canadian|Antarctic|Brazilian|Cuban|Hawaiian|Galapagos|Galápagos|Madagascan|Malagasy|Philippine|"
           r"Bornean|Javan|Iberian|Spanish|Italian|Balearic|Canary|Tibetan|Himalayan|Patagonian|Chilean|"
           r"Peruvian|Bolivian|Colombian|Venezuelan|Guianan|Cape|Moroccan|Egyptian|Arabian|Persian|"
           r"Caspian|Korean|Mongolian|Kenyan|Ethiopian|Nubian|Sahel|Saharan|Socotra|Seychelles|Mauritius|"
           r"Hispaniolan|Jamaican|Puerto Rican|Yucatan|Yucatán|Cozumel|Florida|Californian|California|"
           r"Texas|Alaskan|Greenland|Icelandic|Scottish|Irish|Welsh|English|British|Dutch|German|French|"
           r"Swiss|Alpine|Scandinavian|Nordic|Baltic|Carpathian|Balkan|Turkish|Cyprus|Sardinian|Corsican|"
           r"Sicilian|Cretan|Azores|Madeira|Cape Verde|Tristan|Gough|Henderson|Kerguelen|Macquarie|"
           r"Antipodes|Chatham|Norfolk|Lord Howe|Christmas Island|New Zealand|Tasmanian|Papuan|Bismarck|"
           r"Solomon|Fijian|Samoan|Tongan|Marquesan|Tahitian)")
SPECIES_GEO = re.compile(GEO_ADJ + r"\s+(?:[\w-]+\s+){0,2}" + BIRD_WORD + r"\b", re.I)

APPLIED = r"conservation|management|policy|threat|decline|restoration|protected area|monitoring|endangered|" \
          r"urban|agricultur|land-use|land use|collision|pollut|hunting|trade|mitigat|wind (farm|turbine)|human"
FUNDAMENTAL = r"evolution|mechanis|phylogen|adaptation|physiolog|genom|speciation|theor|selection|" \
              r"neural|development|macroecolog|life.history|biogeograph"


def count_patterns(text: str, vocab: dict[str, str]) -> Counter:
    c = Counter()
    for k, pat in vocab.items():
        n = len(re.findall(pat, text, flags=re.I))
        if n:
            c[k] = n
    return c


def human_list(items: list[str]) -> str:
    items = [i for i in items if i]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


# --------------------------------------------------------------------------- matching

def level(s: dict) -> int:
    """3 high, 2 medium (if unambiguous), 1 low, 0 none -- from the evidence of one candidate.

    inst >= 0.85 is a ROR match (strong); 0.7-0.8 is a match on institution-name words (weaker:
    "Jiangsu University" vs a Jiangsu institute), so it needs bird topics for "high".
    """
    bio, bird, inst = s["bio_share"], s["bird_share"], s["inst_score"]
    bioish = bio >= 0.4 or bird >= 0.05
    if s["name_score"] == 0.85 and bird < 0.05:
        return 1 if bioish else 0          # swapped name order ("Yan Hao"/"Hao Yan") needs bird topics
    ror = inst >= 0.85
    if (ror and (bioish or s["works_count"] <= 3)) or (inst >= 0.7 and bird > 0 and bioish):
        return 3
    if (ror and (bio >= 0.2 or bird > 0)) or (inst >= 0.7 and bio >= 0.4) or (bioish and bird >= 0.1):
        return 2
    # rare name (<= 2 compatible OpenAlex profiles) at the right institution, outside bird topics
    if ror and s["name_score"] >= 0.9 and s.get("n_named", 99) <= 2:
        return 2
    if bioish:
        return 1
    return 0


class Matcher:
    def __init__(self, http: Http, search_fallback: bool = False):
        self.http = http
        # paid search only when asked (or with an API key); otherwise reuse cached searches only
        self.search_fallback = search_fallback
        self.n_search = 0

    # ---- ROR
    def ror_for_affiliation(self, aff: str) -> list[dict]:
        """Return confident ROR matches for an affiliation string (possibly several institutions)."""
        if not aff:
            return []
        parts = [aff] + [p for p in re.split(r"\s*(?:/|;|\s-\s|\s–\s)\s*", aff) if len(p) > 5]
        out, seen = [], set()
        for part in parts[:5]:
            data = self.http.get("ror", ROR, {"affiliation": part[:300]})
            if not data:
                continue
            items = data.get("items") or []
            for it in items[:3]:
                if not (it.get("chosen") or it.get("score", 0) >= 0.9):
                    continue
                org = it["organization"]
                if org["id"] in seen:
                    continue
                seen.add(org["id"])
                name = next((n["value"] for n in org.get("names", []) if "ror_display" in n.get("types", [])),
                            org["id"])
                cc = None
                try:
                    cc = org["locations"][0]["geonames_details"]["country_code"]
                except (KeyError, IndexError):
                    pass
                out.append({"ror": org["id"], "name": name, "country": cc, "score": it.get("score")})
        return out

    # ---- OpenAlex candidates
    def candidates(self, name: str) -> list[dict]:
        """Autocomplete (free) on the full name, first+last, and the surname alone.

        Autocomplete is a prefix search, so "Adam Lendvai" misses "Ádám Zoltán Lendvai";
        the surname-only query catches middle names and nicknames (Alex/Alexander).
        """
        toks = [t for t in re.split(r"\s+", name.strip()) if t]
        queries = [name]
        if len(toks) > 2:
            queries.append(f"{toks[0]} {toks[-1]}")
        if len(toks) >= 2:
            queries.append(toks[-1])
            if len(toks) > 2 and toks[-2].lower() not in PARTICLES:
                queries.append(toks[-2])
            elif len(toks) > 2:
                queries.append(" ".join(toks[-2:]))
        seen, out = set(), []
        for q in dict.fromkeys(queries):
            if len(fold(q)) < 3:
                continue
            data = self.http.get("openalex_autocomplete", f"{OPENALEX}/autocomplete/authors", {"q": q})
            for r in (data or {}).get("results", []):
                aid = r["id"].rsplit("/", 1)[-1]
                if aid in seen:
                    continue
                seen.add(aid)
                out.append(r)
        return out

    def search(self, name: str) -> list[dict]:
        """Full-text author search (10 credits): finds "Julia A. Clarke" for "Julia Clarke"."""
        data = self.http.get("openalex_search", f"{OPENALEX}/authors",
                             {"search": name, "per-page": 15, "select": "id,display_name,works_count"}, paid=True,
                             cache_only=not self.search_fallback)
        self.n_search += data is not None
        return (data or {}).get("results", [])

    def author(self, aid: str) -> dict | None:
        return self.http.get("openalex_author", f"{OPENALEX}/authors/{aid}", {})

    def works(self, aid: str, works_count: int) -> dict:
        sel = "id,doi,display_name,publication_year,publication_date,cited_by_count,primary_location,keywords,type"
        recent = self.http.get("openalex_works", f"{OPENALEX}/works",
                               {"filter": f"author.id:{aid}", "sort": "publication_date:desc", "per-page": 200,
                                "select": sel}, paid=True)
        out = {"recent": (recent or {}).get("results", []), "cited": None, "first_year": None}
        if works_count > 200:
            cited = self.http.get("openalex_works", f"{OPENALEX}/works",
                                  {"filter": f"author.id:{aid}", "sort": "cited_by_count:desc", "per-page": 10,
                                   "select": sel}, paid=True)
            out["cited"] = (cited or {}).get("results", [])
            first = self.http.get("openalex_works", f"{OPENALEX}/works",
                                  {"filter": f"author.id:{aid}", "sort": "publication_year:asc", "per-page": 1,
                                   "select": "id,publication_year"}, paid=True)
            res = (first or {}).get("results", [])
            out["first_year"] = res[0]["publication_year"] if res else None
        return out

    # ---- scoring
    def score(self, presenter: dict, rec: dict, aff_rors: list[dict]) -> dict:
        names = [rec.get("display_name") or ""] + list(rec.get("display_name_alternatives") or [])
        ns = max((name_score(presenter["name"], n) for n in names), default=0.0)
        # institutions (all years) + last known
        insts = []
        for a in rec.get("affiliations") or []:
            inst = a.get("institution") or {}
            insts.append((inst.get("ror"), inst.get("display_name") or "", inst.get("country_code"),
                          max(a.get("years") or [0])))
        for inst in rec.get("last_known_institutions") or []:
            insts.append((inst.get("ror"), inst.get("display_name") or "", inst.get("country_code"), 9999))
        aff = presenter.get("affiliation") or ""
        ror_ids = {r["ror"] for r in aff_rors}
        countries = {r["country"] for r in aff_rors if r.get("country")}
        inst_score, inst_note = 0.0, ""
        for ror, dname, cc, yr in insts:
            if ror and ror in ror_ids:
                s = 1.0 if yr >= 2018 else 0.85
                if s > inst_score:
                    inst_score, inst_note = s, f"institution match (ROR) {dname}" + ("" if yr >= 2018 else f" (until {yr})")
        if inst_score < 0.8 and aff:
            at = inst_tokens(aff)
            for ror, dname, cc, yr in insts:
                it = inst_tokens(dname)
                common = it & at
                if it and len(common) / len(it) >= 0.75 and (common - GENERIC_INST):
                    s = 0.8 if yr >= 2015 else 0.7
                    if s > inst_score:
                        inst_score, inst_note = s, f"institution name overlap {dname}"
        if inst_score < 0.2 and countries:
            if any(cc and cc.upper() in {c.upper() for c in countries} for _, _, cc, _ in insts):
                inst_score, inst_note = 0.2, "same country only"
        topics = rec.get("topics") or []
        tot = sum(t.get("count", 0) for t in topics) or 1
        bio = sum(t.get("count", 0) for t in topics
                  if (t.get("subfield") or {}).get("display_name") in ORG_SUBFIELDS) / tot
        bird = sum(t.get("count", 0) for t in topics if AVIAN_RE.search(t.get("display_name", ""))) / tot
        return {"id": rec["id"].rsplit("/", 1)[-1], "name": rec.get("display_name"), "name_score": ns,
                "inst_score": inst_score, "inst_note": inst_note, "bio_share": round(bio, 2),
                "bird_share": round(bird, 2), "works_count": rec.get("works_count") or 0, "rec": rec}

    def match(self, presenter: dict) -> tuple[dict | None, str, str, list]:
        """Return (chosen candidate score dict | None, confidence, reason, all scored)."""
        aff_rors = self.ror_for_affiliation(presenter.get("affiliation") or "")
        cands = self.candidates(presenter["name"])
        scored, seen = [], set()

        def add(cands_):
            named = [c for c in cands_ if name_score(presenter["name"], c["display_name"]) >= 0.75
                     and c["id"] not in seen]
            named.sort(key=lambda c: c.get("works_count") or 0, reverse=True)
            for c in named[:8]:
                seen.add(c["id"])
                rec = self.author(c["id"].rsplit("/", 1)[-1])
                if rec:
                    scored.append(self.score(presenter, rec, aff_rors))

        add(cands)
        if not any(s["name_score"] >= 0.75 and level(s) >= 2 for s in scored):
            # autocomplete is prefix-only: a full-text search finds middle-name variants
            try:
                toks = presenter["name"].split()
                add(self.search(f"{toks[0]} {toks[-1]}" if len(toks) > 2 else presenter["name"]))
            except BudgetExhausted:
                pass
        scored = [s for s in scored if s["name_score"] >= 0.75]
        for s in scored:
            s["n_named"] = len(scored)
        if not scored:
            hint = f"; autocomplete returned {len(cands)} other name(s)" if cands else ""
            return None, "none", "no OpenAlex author with a matching name" + hint, []

        for s in scored:
            s["level"] = level(s)
        best_level = max(s["level"] for s in scored)
        top = [s for s in scored if s["level"] == best_level]
        # several profiles at the same level: same person split across profiles, or homonyms.
        top.sort(key=lambda s: (s["inst_score"] >= 0.85, s["inst_score"] >= 0.7, s["bird_share"] > 0,
                                s["works_count"]), reverse=True)
        chosen = top[0]
        others = [s for s in scored if s is not chosen]

        def desc(s):
            return (f"{s['id']} '{s['name']}' (works {s['works_count']}, name {s['name_score']:.2f}, "
                    f"inst {s['inst_score']:.1f}{' ' + s['inst_note'] if s['inst_note'] else ''}, "
                    f"bio {s['bio_share']:.2f}, bird {s['bird_share']:.2f})")

        reason = desc(chosen)
        if best_level == 3:
            conf = "high"
        elif best_level == 2:
            competing = [s for s in top[1:] if s["inst_score"] < 0.7 and s["bird_share"] >= 0.1]
            conf = "medium" if not competing or chosen["inst_score"] >= 0.7 else "low"
            if conf == "low":
                reason += "; ambiguous with " + "; ".join(desc(s) for s in competing[:3])
        elif best_level == 1:
            conf = "low"
            reason = "candidate only (no institution match): " + reason
        else:
            conf = "none"
            reason = "name matches but no institution or biology signal: " + reason
        if others and conf in ("high", "medium"):
            same = [s for s in others if s["level"] >= 2]
            if same:
                reason += "; other matching profile(s), possibly split: " + ", ".join(s["id"] for s in same[:4])
        return chosen, conf, reason, scored


# --------------------------------------------------------------------------- profile building

def clean_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    return re.sub(r"^https?://(dx\.)?doi\.org/", "", doi)


def venue_of(w: dict) -> str | None:
    loc = w.get("primary_location") or {}
    src = loc.get("source") or {}
    return src.get("display_name")


def strip_tags(s: str | None) -> str:
    return re.sub(r"<[^>]+>", "", s or "").strip()


def build_summary(p: dict, abstracts: list[dict], works: list[dict], topics: list[dict], keywords: list[str]) -> str:
    name = p["name"]
    ioc_text = " ".join((a["title"] or "") + " " + (a["abstract"] or "") for a in abstracts)
    pub_text = " ".join(strip_tags(w.get("display_name")) for w in works) + " " + " ".join(keywords)
    topic_text = " ".join(t["name"] for t in topics)
    # weight: IOC abstract counts double (it is what they present now)
    text_all = (ioc_text + " ") * 2 + pub_text + " " + topic_text
    methods = count_patterns(text_all, METHODS)
    taxa = count_patterns(text_all, TAXA)
    regions = count_patterns(SPECIES_GEO.sub(" ", ioc_text + " " + pub_text), REGIONS)
    applied = len(re.findall(APPLIED, text_all, flags=re.I))
    fundamental = len(re.findall(FUNDAMENTAL, text_all, flags=re.I))
    if applied + fundamental == 0:
        orient = None
    elif applied > 1.8 * fundamental:
        orient = "mainly applied (conservation/management)"
    elif fundamental > 1.8 * applied:
        orient = "mainly fundamental (evolution/mechanisms)"
    else:
        orient = "a mix of fundamental and applied questions"
    meth = [m for m, n in methods.most_common(3) if n >= 2]
    tax = [t for t, n in taxa.most_common(3) if n >= 2]
    reg = [r for r, n in regions.most_common(3) if n >= 2 and r != "Islands"]

    sentences = []
    if p.get("openalex_id") and topics:
        inst = p.get("last_known_institution")
        head = f"{name}" + (f" ({inst})" if inst else "")
        tops = [t["name"] for t in topics[:3]]
        stats = []
        if p.get("works_count"):
            stats.append(f"{p['works_count']} publications" + (f" since {p['first_pub_year']}" if p.get("first_pub_year") else ""))
        if p.get("h_index"):
            stats.append(f"h-index {p['h_index']}")
        sentences.append(f"{head} publishes mainly on {human_list([t.lower() if not t.isupper() else t for t in tops])}"
                         + (f" ({', '.join(stats)})." if stats else "."))
    else:
        sentences.append(f"No reliable scholarly profile was matched for {name}; this summary is based on the "
                         f"IOC 2026 abstract only.")
    bits = []
    if meth:
        bits.append(f"approach: {human_list(meth)}")
    if tax:
        bits.append(f"focal taxa: {human_list(tax)}")
    if reg:
        bits.append(f"regions: {human_list(reg)}")
    if orient:
        bits.append(f"orientation: {orient}")
    if bits:
        s = "; ".join(bits)
        sentences.append(s[0].upper() + s[1:] + ".")
    titles = [a["title"] for a in abstracts if a.get("title")]
    if titles:
        t = "; ".join(f"“{x}”" for x in titles[:2]) + (f" (+{len(titles) - 2} more)" if len(titles) > 2 else "")
        sentences.append(f"At IOC 2026: {t}.")
    return " ".join(sentences)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--offline", action="store_true", help="use the cache only, no network")
    ap.add_argument("--limit", type=int, default=0, help="only process the first N presenters (testing)")
    ap.add_argument("--search-fallback", action="store_true",
                    help="also run the paid full-text author search (10 credits) when autocomplete finds no "
                         "institution match; on by default when OPENALEX_API_KEY is set")
    args = ap.parse_args()

    abstracts = json.loads((DATA / "abstracts.json").read_text(encoding="utf-8"))
    by_id = {a["id"]: a for a in abstracts}
    groups: dict[str, dict] = {}
    for a in abstracts:
        nm = (a.get("presenter") or {}).get("name")
        if not nm:
            continue
        key = norm_name(nm)
        g = groups.setdefault(key, {"names": Counter(), "affs": Counter(), "abstract_ids": []})
        g["names"][nm] += 1
        if a["presenter"].get("affiliation"):
            g["affs"][a["presenter"]["affiliation"]] += 1
        g["abstract_ids"].append(a["id"])
    presenters = []
    for key, g in groups.items():
        presenters.append({"name": g["names"].most_common(1)[0][0], "name_normalized": key,
                           "affiliation": g["affs"].most_common(1)[0][0] if g["affs"] else None,
                           "abstract_ids": g["abstract_ids"]})
    presenters.sort(key=lambda p: p["name_normalized"])
    if args.limit:
        presenters = presenters[:args.limit]
    print(f"{len(presenters)} unique presenters", file=sys.stderr)

    http = Http(offline=args.offline)
    m = Matcher(http, search_fallback=args.search_fallback or bool(http.api_key))
    state = {"budget_hit": False, "done": 0}
    state_lock = threading.Lock()

    def process(p: dict) -> dict:
        abs_list = [by_id[i] for i in p["abstract_ids"]]
        prof = {**p, "openalex_id": None, "orcid": None, "match_confidence": "none", "match_reason": "",
                "works_count": None, "cited_by_count": None, "h_index": None, "first_pub_year": None,
                "last_known_institution": None, "country": None, "top_topics": [], "top_keywords": [],
                "recent_works": [], "top_cited_works": [], "research_summary": ""}
        try:
            chosen, conf, reason, _ = m.match(p)
        except Exception as e:  # network trouble: keep going
            chosen, conf, reason = None, "none", f"lookup failed: {e.__class__.__name__}"
        prof["match_confidence"] = conf
        prof["match_reason"] = reason
        works: list[dict] = []
        topics: list[dict] = []
        keywords: list[str] = []
        if chosen and conf in ("high", "medium"):
            rec = chosen["rec"]
            topics = [{"name": t["display_name"], "count": t.get("count", 0)} for t in (rec.get("topics") or [])[:10]]
            lki = rec.get("last_known_institutions") or []
            prof.update({
                "openalex_id": chosen["id"],
                "orcid": (rec.get("orcid") or "").replace("https://orcid.org/", "") or None,
                "works_count": rec.get("works_count"),
                "cited_by_count": rec.get("cited_by_count"),
                "h_index": (rec.get("summary_stats") or {}).get("h_index"),
                "last_known_institution": "; ".join(i.get("display_name") for i in lki if i.get("display_name")) or None,
                "country": (lki[0].get("country_code") if lki else None),
                "top_topics": topics,
            })
            wdata = None
            try:                      # served from cache when possible; only new paid calls can fail
                wdata = m.works(chosen["id"], rec.get("works_count") or 0)
            except BudgetExhausted as e:
                if not state["budget_hit"]:
                    print(f"OpenAlex budget exhausted ({p['name']}): {e}", file=sys.stderr)
                state["budget_hit"] = True
            if wdata:
                works = [w for w in wdata["recent"] if (w.get("type") or "article") in WORK_TYPES
                         and w.get("display_name")]
                recent = works[:10]
                cited_pool = wdata["cited"] if wdata["cited"] is not None else works
                cited = sorted(cited_pool, key=lambda w: w.get("cited_by_count") or 0, reverse=True)[:5]
                years = [w["publication_year"] for w in wdata["recent"] if w.get("publication_year")]
                first_year = wdata["first_year"] or (min(years) if years else None)
                kw = Counter()
                for w in works:
                    for kwd in w.get("keywords") or []:
                        kw[kwd.get("display_name")] += 1
                keywords = [k_ for k_, n in kw.most_common(15) if k_]
                prof.update({
                    "first_pub_year": first_year,
                    "top_keywords": keywords,
                    "recent_works": [{"title": strip_tags(w["display_name"]), "year": w.get("publication_year"),
                                      "doi": clean_doi(w.get("doi")), "venue": venue_of(w)} for w in recent],
                    "top_cited_works": [{"title": strip_tags(w["display_name"]), "year": w.get("publication_year"),
                                         "doi": clean_doi(w.get("doi")), "cited_by": w.get("cited_by_count")}
                                        for w in cited],
                })
            else:
                prof["match_reason"] += "; works not fetched (OpenAlex budget) - re-run later"
        prof["research_summary"] = build_summary(prof, abs_list, works, topics, keywords)
        with state_lock:
            state["done"] += 1
            if state["done"] % 25 == 0:
                print(f"  progress {state['done']}/{len(presenters)}  net={http.n_net} cache={http.n_cache} "
                      f"credits_left={http.credits_remaining}", file=sys.stderr, flush=True)
        return prof

    with ThreadPoolExecutor(max_workers=1 if args.offline else WORKERS) as ex:
        out = list(ex.map(process, presenters))        # keeps the input order
    budget_hit = state["budget_hit"]

    order = ["name", "name_normalized", "affiliation", "abstract_ids", "openalex_id", "orcid", "match_confidence",
             "match_reason", "works_count", "cited_by_count", "h_index", "first_pub_year", "last_known_institution",
             "country", "top_topics", "top_keywords", "recent_works", "top_cited_works", "research_summary"]
    out = [{k: p.get(k) for k in order} for p in out]
    (DATA / "presenters.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    conf = Counter(p["match_confidence"] for p in out)
    n = len(out) or 1
    print("match confidence:", dict(conf), file=sys.stderr)
    print(f"high+medium: {100 * (conf['high'] + conf['medium']) / n:.1f}%  "
          f"net requests={http.n_net} cache hits={http.n_cache} credits_left={http.credits_remaining} "
          f"paid search fallback={'on' if m.search_fallback else 'cache only'} ({m.n_search} searches used)", file=sys.stderr)
    if budget_hit:
        print("NOTE: OpenAlex daily budget ran out; re-run later to fill in works.", file=sys.stderr)


if __name__ == "__main__":
    main()
