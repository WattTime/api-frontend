"""Region boundaries and coordinate parsing for the access map."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

# Simplified copies of the /v3/maps outlines, built by scripts/fetch_maps.py
# (see boundary_build.py). Committed with the app; refreshed when a new map is published.
MAPS_DIR = Path(__file__).resolve().parent / "data" / "boundaries"

# /v3/maps and /v3/region-from-loc do not accept the fuel-mix signals. Their region
# lists are identical to these signals' lists (checked at load time in
# boundary_signal_for), so their shapes and location lookups are borrowed.
BORROWED_BOUNDARIES = {
    "marginal_fuel_mix": "co2_moer",
    "average_fuel_mix": "co2_aoer",
}


def boundary_signal_for(signal_type: str, account_regions: dict) -> Optional[str]:
    """The signal whose boundaries and region lookup apply to `signal_type`, or None.

    `account_regions` maps signal_type -> set of regions from my-access. A borrowed
    boundary is used only while the two region lists are identical.
    """
    source = BORROWED_BOUNDARIES.get(signal_type, signal_type)
    if source != signal_type:
        if source not in account_regions or account_regions[source] != account_regions[signal_type]:
            return None
    if not (MAPS_DIR / f"{source}.geojson").exists():
        return None
    return source


def features_by_region(signal_type: str) -> dict:
    """region -> Feature, outlines already simplified for drawing on the map.

    Shared by all visitors (not user data). Cached per version of the file: a push
    to Community Cloud replaces the files without restarting the server, so a
    cache keyed on the signal alone would keep serving the old outlines.
    """
    path = MAPS_DIR / f"{signal_type}.geojson"
    stat = path.stat()
    return _read_features(str(path), stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=32)
def _read_features(path: str, mtime_ns: int, size: int) -> dict:
    """mtime_ns and size are cache keys only: they change when the file is replaced."""
    fc = json.loads(Path(path).read_text(encoding="utf-8"))
    return {f["properties"]["region"]: f for f in fc["features"]}


@dataclass(frozen=True)
class Split:
    included: list  # features of regions in the account
    other: list  # features of covered regions not in the account
    no_shape: list  # region codes in the account with no boundary to draw


def split_by_access(boundary_signal: str, account_regions: set) -> Split:
    feats = features_by_region(boundary_signal)
    included = [f for r, f in feats.items() if r in account_regions]
    other = [f for r, f in feats.items() if r not in account_regions]
    no_shape = sorted(account_regions - feats.keys())
    return Split(included, other, no_shape)


# --------------------------------------------------------------------------- coordinates

_NUM = r"[-+]?\d+(?:\.\d+)?"
_COORD_RE = re.compile(rf"^\s*\(?\s*({_NUM})\s*[,;\s]\s*({_NUM})\s*\)?\s*$")


class CoordinateError(ValueError):
    pass


def parse_coordinates(text: str) -> tuple:
    """Parse "lat, lon" (comma, semicolon or space separated) and range-check it.

    Raises CoordinateError with a message fit to show the user.
    """
    m = _COORD_RE.match(text)
    if not m:
        raise CoordinateError(
            "Enter latitude and longitude as two numbers, for example 41.48, -73.19"
        )
    lat, lon = float(m.group(1)), float(m.group(2))
    if not -90 <= lat <= 90:
        if -90 <= lon <= 90 and -180 <= lat <= 180:
            raise CoordinateError(
                f"Latitude must be between -90 and 90. Did you mean {lon}, {lat}? "
                "Latitude comes first."
            )
        raise CoordinateError("Latitude must be between -90 and 90.")
    if not -180 <= lon <= 180:
        raise CoordinateError("Longitude must be between -180 and 180.")
    return lat, lon
