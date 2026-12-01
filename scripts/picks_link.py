#!/usr/bin/env python3
"""Print an app link that loads data/my-picks.json as suggestions (e.g. on your phone).

    python3 scripts/picks_link.py --app-url https://<user>.github.io/iocongress2026/app/
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from match_talks import phone_link  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ap = argparse.ArgumentParser()
ap.add_argument("--app-url", default="http://localhost:8000/app/")
ap.add_argument("--picks", default=str(ROOT / "data" / "my-picks.json"))
args = ap.parse_args()
picks = json.loads(Path(args.picks).read_text())["picks"]
print(phone_link(args.app_url, [p["id"] for p in picks]))
