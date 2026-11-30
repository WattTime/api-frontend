from datetime import date

import pandas as pd
import pytest

import access


def _model(model, start, end):
    return {
        "model": model,
        "data_start": start,
        "data_end": end,
        "train_start": "2022-01-01",
        "train_end": "2022-12-31",
        "type": "binned_regression",
    }


def _region(code, name, hist_models, fcst_models):
    return {
        "region": code,
        "region_full_name": name,
        "endpoints": [
            {"endpoint": "v3/historical", "models": hist_models},
            {"endpoint": "v3/forecast", "models": fcst_models},
        ],
    }


@pytest.fixture
def access_json():
    return {
        "signal_types": [
            {
                "signal_type": "co2_moer",
                "regions": [
                    _region(
                        "CAISO_NORTH",
                        "California ISO Northern",
                        [_model("2026-03-01", "2023-01-01", None), _model("2024-10-01", "2020-01-01", "2025-12-31")],
                        [_model("2026-03-01", "2023-01-01", None)],
                    ),
                    _region(
                        "PJM_DC",
                        "PJM DC",
                        [_model("2026-03-01", "2023-01-01", "2026-10-31")],
                        [_model("2026-03-01", "2023-01-01", None)],
                    ),
                ],
            },
            {
                "signal_type": "co2_aoer",
                "regions": [
                    _region(
                        "CAISO_NORTH",
                        "California ISO Northern",
                        [_model("2024-01-01", "2021-01-01", "2026-01-01")],
                        [_model("2024-01-01", "2021-01-01", "2026-01-01")],
                    ),
                    _region(
                        "PJM_DC",
                        "PJM DC",
                        [_model("2024-01-01", "2021-01-01", "2026-01-01")],
                        [_model("2024-01-01", "2021-01-01", "2026-01-01")],
                    ),
                ],
            },
        ]
    }


@pytest.fixture
def df(access_json):
    return access.flatten(access_json)


def test_flatten_rows_columns_and_dates(df):
    # co2_moer: CAISO 2 hist + 1 fcst, PJM 1 + 1 ; co2_aoer: 2 x (1 + 1)
    assert len(df) == 9
    assert list(df.columns) == ["signal_type", "region", "region_name", "endpoint", "model", "data_start", "data_end"]
    row = df[(df.region == "CAISO_NORTH") & (df.signal_type == "co2_moer") & (df.endpoint == "v3/historical") & (df.model == "2026-03-01")].iloc[0]
    assert row["data_start"] == date(2023, 1, 1)
    assert isinstance(row["data_start"], date)
    assert row["data_end"] is None or pd.isna(row["data_end"])
    other = df[(df.region == "PJM_DC") & (df.signal_type == "co2_moer") & (df.endpoint == "v3/historical")].iloc[0]
    assert other["data_end"] == date(2026, 10, 31)


def test_signals_ordering():
    frame = pd.DataFrame(
        {"signal_type": ["zeta", "health_damage", "co2_moer", "alpha", "co2_aoer", "co2_moer"], "region": ["R"] * 6}
    )
    # Known signals in SIGNAL_LABELS order (MOER first), then the rest alphabetically.
    assert access.signals(frame) == ["co2_moer", "co2_aoer", "health_damage", "alpha", "zeta"]


def test_is_downloadable():
    frame = pd.DataFrame(
        {
            "signal_type": ["co2_moer", "co2_moer", "curtailment"],
            "region": ["A", "A", "A"],
            "endpoint": ["v3/forecast", "v3/historical", "v3/forecast"],
        }
    )
    assert access.is_downloadable(frame, "co2_moer") is True
    assert access.is_downloadable(frame, "curtailment") is False
    assert access.is_downloadable(frame, "not_there") is False


def test_historical_coverage_newest_model(df):
    cov = access.historical_coverage(df, "co2_moer", "CAISO_NORTH")
    assert cov.model == "2026-03-01"
    assert cov.start == date(2023, 1, 1)
    assert cov.end is None

    cov2 = access.historical_coverage(df, "co2_moer", "PJM_DC")
    assert cov2.end == date(2026, 10, 31)


def test_historical_coverage_none_without_historical_row(access_json):
    access_json["signal_types"][0]["regions"][1]["endpoints"] = [
        {"endpoint": "v3/forecast", "models": [_model("2026-03-01", "2023-01-01", None)]}
    ]
    frame = access.flatten(access_json)
    assert access.historical_coverage(frame, "co2_moer", "PJM_DC") is None
    assert access.historical_coverage(frame, "co2_moer", "NOWHERE") is None


def test_is_basic_only():
    assert access.is_basic_only(pd.DataFrame({"region": ["CAISO_NORTH", "CAISO_NORTH"]})) is True
    assert access.is_basic_only(pd.DataFrame({"region": ["CAISO_NORTH", "PJM_DC"]})) is False
    assert access.is_basic_only(pd.DataFrame({"region": ["PJM_DC"]})) is False


def test_signal_label():
    assert access.signal_label("co2_moer") == "Marginal CO2 emissions rate (MOER) -- co2_moer"
    assert "co2_moer" in access.signal_label("co2_moer")
    assert access.signal_label("curtailment") == "curtailment"
