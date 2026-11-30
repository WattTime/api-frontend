"""Build the map outlines the app draws: simplified copies of /v3/maps boundaries.

Build-time only (needs shapely); the app reads the output and never imports this.
Location lookups use /v3/region-from-loc, which works on the API's full-resolution
shapes, so simplifying here never changes which region a point is in.
"""
from __future__ import annotations

import json
from pathlib import Path

import shapely
from shapely.geometry import mapping, shape

# 0.01 degrees (~1 km) is under one screen pixel at the map's default zoom. It cut
# co2_moer from ~1.0M to ~123k vertices (6.0 -> 0.8 MB sent to the browser).
TOLERANCE_DEG = 0.01
DECIMALS = 4  # ~11 m


def simplify_geometry(geometry: dict) -> dict:
    g = shape(geometry).simplify(TOLERANCE_DEG, preserve_topology=True)
    # set_precision snaps to the rounding grid and repairs what snapping breaks
    # (islets that collapse below 3 points, edges that end up crossing).
    return mapping(shapely.set_precision(g, 10.0 ** -DECIMALS))


def simplify_collection(fc: dict) -> dict:
    """FeatureCollection with simplified geometry; properties and the API's meta kept."""
    meta = dict(fc.get("meta") or {})
    meta["display_simplification"] = {"tolerance_deg": TOLERANCE_DEG, "decimals": DECIMALS}
    return {
        "type": "FeatureCollection",
        "meta": meta,
        "features": [
            {"type": "Feature", "properties": f["properties"], "geometry": simplify_geometry(f["geometry"])}
            for f in fc["features"]
        ],
    }


def build(raw_path: Path, out_path: Path) -> dict:
    out = simplify_collection(json.loads(raw_path.read_text(encoding="utf-8")))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Compact JSON; coordinates are already rounded to DECIMALS.
    out_path.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    return out
