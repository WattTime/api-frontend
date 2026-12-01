import os
import json

import pytest

import geo
from geo import CoordinateError


@pytest.mark.parametrize(
    "text",
    ["41.48, -73.19", "41.48,-73.19", "41.48 -73.19", "(41.48, -73.19)", "41.48; -73.19"],
)
def test_parse_accepts_formats(text):
    assert geo.parse_coordinates(text) == (41.48, -73.19)


@pytest.mark.parametrize("text", ["abc", "", "41.48", "1,2,3"])
def test_parse_rejects_malformed(text):
    with pytest.raises(CoordinateError):
        geo.parse_coordinates(text)


def test_parse_swapped_but_in_range_is_returned_as_given():
    assert geo.parse_coordinates("-73.19, 41.48") == (-73.19, 41.48)


def test_parse_swap_hint():
    # Swapped pair would be valid (lat 41, lon 120) -> hint offered.
    with pytest.raises(CoordinateError) as exc:
        geo.parse_coordinates("120, 41")
    assert "Latitude comes first" in str(exc.value)


def test_parse_no_swap_hint_when_swap_also_invalid():
    # Swapped pair (41, 200) is still out of range -> plain latitude message, no hint.
    with pytest.raises(CoordinateError) as exc:
        geo.parse_coordinates("200, 41")
    assert "Latitude comes first" not in str(exc.value)


def test_parse_latitude_out_of_range():
    with pytest.raises(CoordinateError) as exc:
        geo.parse_coordinates("95, 200")
    assert "Latitude must be between -90 and 90" in str(exc.value)


def test_parse_longitude_out_of_range():
    with pytest.raises(CoordinateError) as exc:
        geo.parse_coordinates("41, 190")
    assert "Longitude must be between -180 and 180" in str(exc.value)


# --------------------------------------------------------------- boundaries


def _fc(regions):
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"region": r}, "geometry": {"type": "Point", "coordinates": [0, 0]}}
            for r in regions
        ],
    }


@pytest.fixture
def maps_dir(tmp_path, monkeypatch):
    (tmp_path / "co2_moer.geojson").write_text(json.dumps(_fc(["A", "B", "C"])), encoding="utf-8")
    monkeypatch.setattr(geo, "MAPS_DIR", tmp_path)
    geo._read_features.cache_clear()
    yield tmp_path
    geo._read_features.cache_clear()


def test_boundary_signal_for(maps_dir):
    same = {"co2_moer": {"A", "B"}, "marginal_fuel_mix": {"A", "B"}}
    diff = {"co2_moer": {"A", "B"}, "marginal_fuel_mix": {"A"}}
    assert geo.boundary_signal_for("marginal_fuel_mix", same) == "co2_moer"
    assert geo.boundary_signal_for("marginal_fuel_mix", diff) is None
    assert geo.boundary_signal_for("marginal_fuel_mix", {"marginal_fuel_mix": {"A"}}) is None
    assert geo.boundary_signal_for("co2_moer", same) == "co2_moer"
    assert geo.boundary_signal_for("curtailment", {"curtailment": {"A"}}) is None


def test_split_by_access(maps_dir):
    split = geo.split_by_access("co2_moer", {"A", "Z", "M"})
    assert [f["properties"]["region"] for f in split.included] == ["A"]
    assert sorted(f["properties"]["region"] for f in split.other) == ["B", "C"]
    assert split.no_shape == ["M", "Z"]


def test_boundary_build_simplifies_and_rounds():
    import boundary_build
    import shapely
    from shapely.geometry import shape

    # A square with 400 nearly collinear points along each edge
    import numpy as np
    t = np.linspace(0, 1, 400, endpoint=False)
    edge = lambda a, b: [[a[0] + (b[0] - a[0]) * s, a[1] + (b[1] - a[1]) * s + 1e-7 * np.sin(s * 50)] for s in t]
    ring = edge((0, 0), (1, 0)) + edge((1, 0), (1, 1)) + edge((1, 1), (0, 1)) + edge((0, 1), (0, 0))
    ring.append(ring[0])
    geom = {"type": "Polygon", "coordinates": [ring]}

    out = boundary_build.simplify_geometry(geom)
    g_in, g_out = shape(geom), shape(out)
    assert shapely.get_num_coordinates(g_out) < 20
    assert g_out.is_valid and not g_out.is_empty
    assert abs(g_out.area - g_in.area) < 0.01
    flat = [c for c in out["coordinates"][0] for c in c]
    assert all(round(v, boundary_build.DECIMALS) == v for v in flat)


def test_replaced_outline_file_is_read_again_without_a_restart(maps_dir):
    assert sorted(geo.features_by_region("co2_moer")) == ["A", "B", "C"]
    path = maps_dir / "co2_moer.geojson"
    path.write_text(json.dumps(_fc(["A", "B", "C", "D"])), encoding="utf-8")
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))  # coarse clocks
    assert sorted(geo.features_by_region("co2_moer")) == ["A", "B", "C", "D"]
