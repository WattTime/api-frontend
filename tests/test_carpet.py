import numpy as np
import pandas as pd
import pytest

import carpet


def _points(start_utc, periods, freq="5min", values=None):
    times = pd.date_range(start_utc, periods=periods, freq=freq, tz="UTC")
    vals = values if values is not None else np.arange(periods, dtype=float) + 1.0
    return [{"point_time": t.isoformat(), "value": float(v)} for t, v in zip(times, vals)]


def test_carpet_ordinary_day_shape():
    # 2026-06-15 local midnight in Los Angeles (PDT, UTC-7) is 07:00 UTC.
    df = carpet.to_frame(_points("2026-06-15T07:00:00", 288), "America/Los_Angeles")
    grid = carpet.carpet_grid(df, 5, "5-minute (as published)")
    assert grid.z.shape == (288, 1)
    assert grid.z.index[0] == "00:00"
    assert grid.z.index[-1] == "23:55"
    assert not grid.z.isna().any().any()


def test_carpet_spring_forward_gap():
    # 2026-03-08 local midnight in New York (EST, UTC-5) is 05:00 UTC; day has 23 h.
    df = carpet.to_frame(_points("2026-03-08T05:00:00", 23 * 12), "America/New_York")
    grid = carpet.carpet_grid(df, 5, "5-minute (as published)")
    col = grid.z[pd.Timestamp("2026-03-08").date()]
    gap = [f"02:{m:02d}" for m in range(0, 60, 5)]
    assert col.loc[gap].isna().all()
    assert col.drop(gap).notna().all()


def test_carpet_fall_back_mean():
    # 2026-11-01: 01:00 EDT = 05:00 UTC, 01:00 EST = 06:00 UTC.
    points = [
        {"point_time": "2026-11-01T05:00:00+00:00", "value": 100.0},
        {"point_time": "2026-11-01T06:00:00+00:00", "value": 300.0},
    ]
    df = carpet.to_frame(points, "America/New_York")
    grid = carpet.carpet_grid(df, 5, "5-minute (as published)")
    assert grid.z.loc["01:00", pd.Timestamp("2026-11-01").date()] == 200.0


def test_carpet_half_hour_offset_zone():
    df = carpet.to_frame([{"point_time": "2026-06-15T00:00:00+00:00", "value": 7.0}], "Asia/Kolkata")
    grid = carpet.carpet_grid(df, 5, "5-minute (as published)")
    col = grid.z[pd.Timestamp("2026-06-15").date()]
    assert col.loc["05:30"] == 7.0
    assert col.drop("05:30").isna().all()


def test_carpet_long_span_keeps_requested_resolution():
    # No automatic switch to hourly for long spans: the caller chooses.
    df = carpet.to_frame(_points("2026-01-01T00:00:00", 121 * 288), "UTC")
    grid = carpet.carpet_grid(df, 5, "5-minute (as published)")
    assert grid.z.shape == (288, 121)


def test_resample_hourly_mean_on_local_clock():
    # 24 five-minute readings starting 00:00 UTC; values 1..24.
    df = carpet.to_frame(_points("2026-06-15T00:00:00", 24), "UTC")
    out = carpet.resample(df, 60, 300)
    assert list(out["value"]) == [6.5, 18.5]
    assert list(out["point_time_utc"].dt.strftime("%H:%M")) == ["00:00", "01:00"]


def test_resample_native_resolution_is_unchanged():
    df = carpet.to_frame(_points("2026-06-15T00:00:00", 24), "UTC")
    assert carpet.resample(df, 5, 300) is df


def test_resample_half_hour_zone_bins_on_local_hours():
    # Kolkata is UTC+5:30, so local 06:00-06:55 is 00:30-01:25 UTC.
    df = carpet.to_frame(_points("2026-06-15T00:30:00", 12), "Asia/Kolkata")
    out = carpet.resample(df, 60, 300)
    assert len(out) == 1
    assert out["point_time_local"].iloc[0].strftime("%H:%M") == "06:00"
    assert out["point_time_utc"].iloc[0].strftime("%H:%M") == "00:30"


def test_resample_fall_back_hours_stay_separate():
    # 2026-11-01 New York: 01:00-01:55 happens twice (EDT 05:00 UTC, EST 06:00 UTC).
    df = carpet.to_frame(_points("2026-11-01T05:00:00", 24), "America/New_York")
    out = carpet.resample(df, 60, 300)
    assert list(out["point_time_utc"].dt.strftime("%H:%M")) == ["05:00", "06:00"]
    assert list(out["value"]) == [6.5, 18.5]


def test_resolution_choices_only_coarser():
    assert carpet.resolution_choices(300) == {
        "5-minute (as published)": 5, "15-minute averages": 15, "Hourly averages": 60,
    }
    assert carpet.resolution_choices(3600) == {"Hourly (as published)": 60}


def test_convert_units_uses_exact_pound():
    df = carpet.to_frame(_points("2026-06-15T00:00:00", 2, values=[1000.0, 0.0]), "UTC")
    kg = carpet.convert_units(df, "lbs_co2_per_mwh", "kg_co2_per_mwh")
    assert list(kg["value"]) == [pytest.approx(453.59237), 0.0]
    t = carpet.convert_units(df, "lbs_co2_per_mwh", "t_co2_per_mwh")
    assert t["value"].iloc[0] == pytest.approx(0.45359237)
    assert carpet.convert_units(df, "lbs_co2_per_mwh", "lbs_co2_per_mwh") is df


def test_unit_choices():
    assert carpet.unit_choices("lbs_co2_per_mwh")[0] == "lbs_co2_per_mwh"
    assert carpet.unit_choices("$_per_mwh") == ["$_per_mwh"]


def _frame_with_values(values, tz="UTC"):
    return carpet.to_frame(_points("2026-06-15T00:00:00", len(values), freq="1h", values=values), tz)


def test_summarize_zero_share_only_for_moer():
    df = _frame_with_values([0.0, 0.0, 5.0, 10.0])
    assert carpet.summarize(df, "co2_moer").zero_share == pytest.approx(0.5)
    assert carpet.summarize(df, "co2_aoer").zero_share is None
    assert carpet.summarize(df, "curtailment").zero_share is None


def test_summarize_no_clean_dirty_hour_for_curtailment():
    df = _frame_with_values([0.0, 3.0, 5.0, 1.0])
    s = carpet.summarize(df, "curtailment")
    assert s.cleanest_hour is None and s.dirtiest_hour is None
    m = carpet.summarize(df, "co2_moer")
    assert m.cleanest_hour == "00:00"
    assert m.dirtiest_hour == "02:00"


def test_csv_frame_layout():
    df = carpet.to_frame(_points("2026-06-15T07:00:00", 3), "America/Los_Angeles")
    out = carpet.csv_frame(df, "CAISO_NORTH", "co2_moer", "lbs_co2_per_mwh", "2026-03-01")
    assert list(out.columns) == [
        "point_time_UTC",
        "point_time_local",
        "value",
        "region",
        "signal_type",
        "units",
        "model_date",
    ]
    assert out["point_time_UTC"].str.endswith("Z").all()
    assert out["point_time_UTC"].iloc[0] == "2026-06-15T07:00:00Z"
    assert out["point_time_local"].iloc[0] == "2026-06-15 00:00:00"
    assert not out["point_time_local"].str.contains(r"[+Z]|-\d\d:\d\d$").any()


def test_to_frame_empty():
    df = carpet.to_frame([], "America/New_York")
    assert df.empty
    assert list(df.columns) == ["point_time_utc", "point_time_local", "value"]


def _grid_with_zeros():
    idx = pd.date_range("2026-03-10", periods=288 * 2, freq="5min", tz="UTC")
    vals = [0.0 if i % 4 == 0 else 600.0 + (i % 288) for i in range(len(idx))]
    df = carpet.to_frame([{"point_time": t.isoformat(), "value": v} for t, v in zip(idx, vals)], "America/Los_Angeles")
    return carpet.carpet_grid(df, 5, "5-minute (as published)")


def test_zero_highlighted_splits_zero_and_nonzero_layers():
    grid = _grid_with_zeros()
    fig = carpet.carpet_figure(grid, "MOER", "X", "America/Los_Angeles", "lbs_co2_per_mwh", "co2_moer",
                               style=carpet.STYLE_ZERO_HIGHLIGHTED)
    zero_layer, fossil_layer = fig.data
    zl = pd.DataFrame(zero_layer.z)
    fl = pd.DataFrame(fossil_layer.z)
    # every cell belongs to exactly one layer
    assert ((zl.notna() ^ fl.notna()) | (zl.isna() & fl.isna() & grid.z.reset_index(drop=True).isna().to_numpy())).all().all()
    assert (zl.stack().dropna() == 0).all()
    assert (fl.stack().dropna() != 0).all()
    assert zero_layer.colorscale[0][1] == carpet.ZERO_COLOR
    # fossil ramp starts at the non-zero range, not at zero, and contains no green
    assert fossil_layer.zmin > 0
    assert "#83c341" not in [c for _, c in fossil_layer.colorscale]


def test_zero_highlighted_ignored_for_non_emissions_signal():
    grid = _grid_with_zeros()
    fig = carpet.carpet_figure(grid, "Curtailment", "X", "UTC", "percent", "curtailment",
                               style=carpet.STYLE_ZERO_HIGHLIGHTED)
    assert len(fig.data) == 1


def test_default_style_is_single_layer_clean_to_dirty():
    grid = _grid_with_zeros()
    fig = carpet.carpet_figure(grid, "MOER", "X", "America/Los_Angeles", "lbs_co2_per_mwh", "co2_moer")
    assert len(fig.data) == 1
    assert fig.layout.paper_bgcolor == "#ffffff"

