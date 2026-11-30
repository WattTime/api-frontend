"""Refresh the map outlines: pull /v3/maps, then write simplified copies for the app.

Usage (from the repo root):
    pixi run fetch-maps                     # every signal in the account's my-access
    pixi run fetch-maps co2_aoer co2_moer   # just these
    pixi run fetch-maps --skip-fetch        # rebuild from the raw files already on disk

Fetching needs WATTTIME_USER / WATTTIME_PASSWORD for an ANALYST or PRO account.
Raw full-resolution files go to data/maps/ (git-ignored, large). The simplified
files the app draws go to data/boundaries/ and are committed; commit them after
a refresh and redeploy. Each file keeps the API's meta.last_updated. Finally it
lists any mapped region missing from data/region_timezone.csv (exit code 1).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

import access  # noqa: E402
import boundary_build  # noqa: E402
import wt_api  # noqa: E402

RAW_DIR = ROOT / "data" / "maps"
TZ_CSV = ROOT / "data" / "region_timezone.csv"
OUT_DIR = ROOT / "data" / "boundaries"


def fetch(wanted: list) -> list:
    token = wt_api.login(os.environ["WATTTIME_USER"], os.environ["WATTTIME_PASSWORD"])
    wanted = wanted or access.signals(access.flatten(wt_api.my_access(token)))
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    fetched = []
    for signal_type in wanted:
        try:
            fc = wt_api.maps(token, signal_type)
        except wt_api.BadRequest as exc:
            print(f"SKIP {signal_type}: {exc}")
            continue
        (RAW_DIR / f"{signal_type}.geojson").write_text(json.dumps(fc), encoding="utf-8")
        fetched.append(signal_type)
    return fetched


def main(argv: list) -> int:
    skip_fetch = "--skip-fetch" in argv
    wanted = [a for a in argv if not a.startswith("--")]
    if skip_fetch:
        signals = wanted or sorted(p.stem for p in RAW_DIR.glob("*.geojson"))
    else:
        signals = fetch(wanted)
    for signal_type in signals:
        raw = RAW_DIR / f"{signal_type}.geojson"
        out = OUT_DIR / f"{signal_type}.geojson"
        fc = boundary_build.build(raw, out)
        print(
            f"OK   {signal_type}: {len(fc['features'])} regions, "
            f"{raw.stat().st_size / 1e6:.1f} MB raw -> {out.stat().st_size / 1e6:.2f} MB, "
            f"last_updated {fc['meta'].get('last_updated')}"
        )
    return check_timezones()


def check_timezones() -> int:
    """Every region on a map needs a row in data/region_timezone.csv (its local
    time for dates and the heatmap). List any that are missing."""
    known = set(pd.read_csv(TZ_CSV)["region"])
    missing = {}
    for path in sorted(OUT_DIR.glob("*.geojson")):
        regions = {f["properties"]["region"] for f in json.loads(path.read_text(encoding="utf-8"))["features"]}
        if regions - known:
            missing[path.stem] = sorted(regions - known)
    if not missing:
        print(f"Time zones: every mapped region is in {TZ_CSV.name}.")
        return 0
    print(f"Time zones: add these regions to {TZ_CSV.name} (region,timezone with an IANA name):")
    for signal_type, regions in missing.items():
        print(f"  {signal_type}: {', '.join(regions)}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
