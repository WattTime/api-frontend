"""Turn the /v3/my-access JSON into a flat table and answer questions about it."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

import pandas as pd

# Plain-language names for signals this tool knows. Anything else in my-access is
# shown by its code only -- names are never guessed.
SIGNAL_LABELS = {
    "co2_moer": "Marginal CO2 emissions rate (MOER)",
    "co2_aoer": "Average CO2 emissions rate (AOER)",
    "health_damage": "Health damage",
}

HISTORICAL_ENDPOINT = "v3/historical"


def signal_label(signal_type: str) -> str:
    name = SIGNAL_LABELS.get(signal_type)
    return f"{name} -- {signal_type}" if name else signal_type


def flatten(access_json: dict) -> pd.DataFrame:
    """One row per signal_type x region x endpoint x model (same nesting the SDK walks)."""
    rows = []
    for sig in access_json["signal_types"]:
        for reg in sig["regions"]:
            for ep in reg["endpoints"]:
                for model in ep["models"]:
                    rows.append(
                        {
                            "signal_type": sig["signal_type"],
                            "region": reg["region"],
                            "region_name": reg["region_full_name"],
                            "endpoint": ep["endpoint"],
                            "model": model["model"],
                            "data_start": model["data_start"],
                            "data_end": model["data_end"],  # None = still updating
                        }
                    )
    cols = ["signal_type", "region", "region_name", "endpoint", "model", "data_start", "data_end"]
    df = pd.DataFrame(rows, columns=cols)
    df["data_start"] = pd.to_datetime(df["data_start"]).dt.date
    df["data_end"] = pd.to_datetime(df["data_end"]).dt.date
    return df


def signals(access: pd.DataFrame) -> list:
    """Known signals in SIGNAL_LABELS order (MOER first), then any others alphabetically."""
    known = list(SIGNAL_LABELS)
    return sorted(
        access["signal_type"].unique(),
        key=lambda s: (0, known.index(s), "") if s in SIGNAL_LABELS else (1, 0, s),
    )


def regions(access: pd.DataFrame, signal_type: str) -> set:
    return set(access.loc[access["signal_type"] == signal_type, "region"])


def is_downloadable(access: pd.DataFrame, signal_type: str) -> bool:
    """True if any region has a /v3/historical row for this signal."""
    sub = access[access["signal_type"] == signal_type]
    return bool((sub["endpoint"] == HISTORICAL_ENDPOINT).any())


@dataclass(frozen=True)
class Coverage:
    model: str
    start: date
    end: Optional[date]  # None = still updating


def historical_coverage(access: pd.DataFrame, signal_type: str, region: str) -> Optional[Coverage]:
    """Date span of the newest historical model for this signal and region, or None."""
    sub = access[
        (access["signal_type"] == signal_type)
        & (access["region"] == region)
        & (access["endpoint"] == HISTORICAL_ENDPOINT)
    ]
    if sub.empty:
        return None
    row = sub.sort_values("model").iloc[-1]
    end = row["data_end"]
    return Coverage(model=str(row["model"]), start=row["data_start"], end=None if pd.isna(end) else end)


def is_basic_only(access: pd.DataFrame) -> bool:
    """True when the account holds nothing beyond the free CAISO_NORTH region."""
    return set(access["region"]) <= {"CAISO_NORTH"}
