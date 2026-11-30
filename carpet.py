"""Data preparation, summary numbers and the carpet (day x time-of-day) chart."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Optional

import pandas as pd
import plotly.graph_objects as go

TZ_CSV = Path(__file__).resolve().parent / "data" / "region_timezone.csv"

# Signals where low is clean: drawn on the brand clean-to-dirty scale.
EMISSIONS_SIGNALS = {"co2_moer", "co2_aoer", "health_damage"}
CLEAN_TO_DIRTY = [[0.0, "#83c341"], [0.5, "#fbd20b"], [1.0, "#cc4125"]]
NEUTRAL_SCALE = [[0.0, "#dbf0f2"], [1.0, "#434343"]]

# "Zero highlighted" style: zero gets its own color; non-zero values use a
# no-green fossil ramp (storage yellow -> solar yellow -> gas -> coal; OKLab
# lightness 0.92 -> 0.87 -> 0.72 -> 0.57) stretched over the non-zero range only.
ZERO_COLOR = "#0b478e"  # requested exception to the brand palette
FOSSIL_RAMP = [[0.0, "#fce77c"], [0.33, "#fbd20b"], [0.67, "#e08b66"], [1.0, "#cc4125"]]
FOSSIL_LOW_PERCENTILE = 0.01
# Top of the color scale; the highest 1% of values share the top color.
COLOR_HIGH_PERCENTILE = 0.99

STYLE_CLEAN_TO_DIRTY = "Clean to dirty"
STYLE_ZERO_HIGHLIGHTED = "Zero highlighted"
STYLES = (STYLE_CLEAN_TO_DIRTY, STYLE_ZERO_HIGHLIGHTED)
BG = "#ffffff"

UNIT_LABELS = {
    "lbs_co2_per_mwh": "lbs CO2/MWh",
    "kg_co2_per_mwh": "kg CO2/MWh",
    "g_co2_per_kwh": "g CO2/kWh",
    "t_co2_per_mwh": "tonnes CO2/MWh",
    "$_per_mwh": "$/MWh",
}

KG_PER_LB = 0.45359237  # exact, by definition of the international pound
# API units -> {offered units: multiplier}. The first entry is the API's own unit.
UNIT_CONVERSIONS = {
    "lbs_co2_per_mwh": {
        "lbs_co2_per_mwh": 1.0,
        "kg_co2_per_mwh": KG_PER_LB,
        "g_co2_per_kwh": KG_PER_LB,  # 1 kg/MWh = 1 g/kWh
        "t_co2_per_mwh": KG_PER_LB / 1000,
    },
}


def unit_label(units: str) -> str:
    return UNIT_LABELS.get(units, units)


def unit_choices(api_units: str) -> list:
    """Units this value can be shown in; just the API's own unit when no conversion is defined."""
    return list(UNIT_CONVERSIONS.get(api_units, {api_units: 1.0}))


def convert_units(df: pd.DataFrame, api_units: str, to_units: str) -> pd.DataFrame:
    if to_units == api_units:
        return df
    return df.assign(value=df["value"] * UNIT_CONVERSIONS[api_units][to_units])


# Time resolution: minutes per interval. Averages are bins on the local clock, so an
# hourly value is the mean of the readings from HH:00 to HH:55 local time.
RESOLUTION_MINUTES = {"15-minute averages": 15, "Hourly averages": 60}


def resolution_choices(period_seconds: int) -> dict:
    """label -> minutes, starting with the data as published. Only coarser averages are offered."""
    native = max(1, period_seconds // 60)
    native_label = f"{native}-minute (as published)" if native < 60 else "Hourly (as published)"
    out = {native_label: native}
    out.update({k: m for k, m in RESOLUTION_MINUTES.items() if m > native})
    return out


def resample(df: pd.DataFrame, minutes: int, period_seconds: int) -> pd.DataFrame:
    """Mean over `minutes`-long bins aligned to the local wall clock (period-starting).

    Binning on the local clock keeps hours whole in half-hour-offset zones (e.g.
    Asia/Kolkata). The two repeated fall-back hours have different UTC offsets and
    stay separate bins. A bin's time is its start, in UTC and local time.
    """
    if minutes * 60 <= period_seconds or df.empty:
        return df
    utc = df["point_time_utc"]
    offset = df["point_time_local"].dt.tz_localize(None) - utc.dt.tz_localize(None)
    bin_utc = (utc + offset).dt.floor(f"{minutes}min") - offset
    out = df.groupby(bin_utc, sort=True)["value"].mean().rename_axis("point_time_utc").reset_index()
    out["point_time_local"] = out["point_time_utc"].dt.tz_convert(df["point_time_local"].dt.tz)
    return out[["point_time_utc", "point_time_local", "value"]]


@lru_cache(maxsize=1)
def _tz_table() -> dict:
    df = pd.read_csv(TZ_CSV)
    return dict(zip(df["region"], df["timezone"]))


def region_timezone(region: str) -> Optional[str]:
    """IANA timezone name for a region, or None if the table lacks it."""
    return _tz_table().get(region)


def to_frame(points: list, tz: str) -> pd.DataFrame:
    """API points -> frame with UTC and local timestamps. Empty input gives an empty frame."""
    df = pd.DataFrame(points, columns=["point_time", "value"])
    df["point_time_utc"] = pd.to_datetime(df["point_time"], utc=True)
    df["point_time_local"] = df["point_time_utc"].dt.tz_convert(tz)
    return df[["point_time_utc", "point_time_local", "value"]]


def csv_frame(df: pd.DataFrame, region: str, signal_type: str, units: str, model_date: str) -> pd.DataFrame:
    """Download layout: UTC and local (wall-clock, no offset) times plus provenance columns."""
    return pd.DataFrame(
        {
            "point_time_UTC": df["point_time_utc"].dt.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "point_time_local": df["point_time_local"].dt.strftime("%Y-%m-%d %H:%M:%S"),
            "value": df["value"],
            "region": region,
            "signal_type": signal_type,
            "units": units,
            "model_date": model_date,
        }
    )


@dataclass(frozen=True)
class Summary:
    highest: float
    lowest: float
    mean: float
    zero_share: Optional[float]  # co2_moer only: share of intervals at exactly zero
    cleanest_hour: Optional[str]  # emissions signals only, local clock hour
    dirtiest_hour: Optional[str]


def summarize(df: pd.DataFrame, signal_type: str) -> Summary:
    v = df["value"]
    zero_share = float((v == 0).mean()) if signal_type == "co2_moer" else None
    cleanest = dirtiest = None
    if signal_type in EMISSIONS_SIGNALS:
        hourly = v.groupby(df["point_time_local"].dt.hour).mean()
        cleanest = f"{int(hourly.idxmin()):02d}:00"
        dirtiest = f"{int(hourly.idxmax()):02d}:00"
    return Summary(float(v.max()), float(v.min()), float(v.mean()), zero_share, cleanest, dirtiest)


@dataclass(frozen=True)
class CarpetGrid:
    z: pd.DataFrame  # index: time-of-day label "HH:MM", columns: local date
    resolution_label: str


def carpet_grid(df: pd.DataFrame, slot_minutes: int, resolution: str) -> CarpetGrid:
    """Pivot to local time-of-day x local date, one row per `slot_minutes`.

    Pass data already at that resolution (see resample); `resolution` is the
    label shown on the chart. Daylight-saving: the skipped spring-forward hour has
    no data and stays blank; the repeated fall-back hour holds two values per slot
    and shows their mean.
    """
    local = df["point_time_local"]
    minutes = local.dt.hour * 60 + (local.dt.minute // slot_minutes) * slot_minutes
    tod = minutes.map(lambda m: f"{m // 60:02d}:{m % 60:02d}")
    z = df.assign(tod=tod, day=local.dt.date).pivot_table(
        index="tod", columns="day", values="value", aggfunc="mean"
    )
    all_slots = [f"{m // 60:02d}:{m % 60:02d}" for m in range(0, 24 * 60, slot_minutes)]
    return CarpetGrid(z.reindex(all_slots), resolution)


def carpet_figure(
    grid: CarpetGrid,
    signal_name: str,
    region_label: str,
    tz: str,
    units: str,
    signal_type: str,
    style: str = STYLE_CLEAN_TO_DIRTY,
) -> go.Figure:
    """Day x time-of-day heatmap.

    style STYLE_ZERO_HIGHLIGHTED (emissions signals only): cells exactly at zero are
    drawn in ZERO_COLOR as their own layer; every other cell uses FOSSIL_RAMP, scaled
    from the 1st to the 99th percentile of the non-zero values so the ramp is spent
    on the fossil range instead of on the distance from zero.
    """
    z = grid.z
    arr = z.to_numpy()
    x = [pd.Timestamp(d) for d in z.columns]
    y = list(z.index)
    unit_txt = unit_label(units)
    hover = "%{x|%b %d, %Y} %{y}<br>%{z:,.4~g} " + unit_txt + "<extra></extra>"
    first, last = z.columns.min(), z.columns.max()
    values = arr.ravel()
    values = values[~pd.isna(values)]

    zero_mode = style == STYLE_ZERO_HIGHLIGHTED and signal_type in EMISSIONS_SIGNALS
    if zero_mode:
        nonzero = values[values != 0]
        zero_share = float((values == 0).mean()) if len(values) else 0.0
        zmin = float(pd.Series(nonzero).quantile(FOSSIL_LOW_PERCENTILE)) if len(nonzero) else None
        zmax = float(pd.Series(nonzero).quantile(COLOR_HIGH_PERCENTILE)) if len(nonzero) else None
        traces = [
            go.Heatmap(  # zero layer: 0 where zero, blank elsewhere
                z=pd.DataFrame(arr).where(pd.DataFrame(arr) == 0).to_numpy(),
                x=x, y=y,
                colorscale=[[0, ZERO_COLOR], [1, ZERO_COLOR]],
                showscale=False,
                hovertemplate=hover,
            ),
            go.Heatmap(  # non-zero layer
                z=pd.DataFrame(arr).where(pd.DataFrame(arr) != 0).to_numpy(),
                x=x, y=y,
                colorscale=FOSSIL_RAMP,
                zmin=zmin, zmax=zmax,
                colorbar=dict(title=dict(text=unit_txt, side="right")),
                hovertemplate=hover,
            ),
        ]
        scale_note = (
            f"<span style='color:{ZERO_COLOR}'>&#9632;</span> zero ({zero_share:.0%} of cells). "
            "Other values: 1st to 99th percentile of non-zero values; values beyond share the end colors."
        )
    else:
        scale = CLEAN_TO_DIRTY if signal_type in EMISSIONS_SIGNALS else NEUTRAL_SCALE
        zmin = float(values.min()) if len(values) else None
        zmax = float(pd.Series(values).quantile(COLOR_HIGH_PERCENTILE)) if len(values) else None
        traces = [
            go.Heatmap(
                z=arr, x=x, y=y,
                colorscale=scale,
                zmin=zmin, zmax=zmax,
                colorbar=dict(title=dict(text=unit_txt, side="right")),
                hovertemplate=hover,
            )
        ]
        scale_note = "Color scale tops out at the 99th percentile; higher values share the top color."

    fig = go.Figure(traces)
    fig.update_layout(
        title=dict(
            text=(
                f"<b>{signal_name}</b> -- {region_label}<br>"
                f"<span style='font-size:13px;color:#434343'>{first:%b %d, %Y} to {last:%b %d, %Y}, "
                f"{grid.resolution_label.lower()}.<br>{scale_note}</span>"
            ),
            font=dict(family="Lexend Deca, sans-serif", size=20),
        ),
        font=dict(family="Poppins, sans-serif", color="#000000"),
        paper_bgcolor=BG,
        plot_bgcolor=BG,
        height=560,
        margin=dict(t=120, l=90, r=30, b=70),
        xaxis=dict(title=dict(text="<b>Day</b><br><span style='font-size:11px'>local date</span>")),
        yaxis=dict(
            title=dict(text=f"<b>Time of day</b><br><span style='font-size:11px'>local time, {tz}</span>"),
            tickmode="array",
            tickvals=[t for t in z.index if t.endswith(":00") and int(t[:2]) % 3 == 0],
        ),
    )
    return fig
