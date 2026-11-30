"""The access map: pydeck layers for regions, the selected region and the pin."""
from __future__ import annotations

import json
from typing import Optional

import pydeck as pdk
from pydeck.bindings.json_tools import default_serialize


class CompactDeck(pdk.Deck):
    """pydeck serializes with indent=2, which makes full-resolution boundaries
    ~5x larger (co2_moer: 107 MB vs 19.5 MB). Streamlit calls to_json() to send
    the map, so emit compact JSON instead."""

    def to_json(self):
        return json.dumps(self, sort_keys=True, default=default_serialize, separators=(",", ":"))

# Brand palette (RGBA)
INCLUDED_FILL = [251, 210, 11, 170]  # #fbd20b
OTHER_FILL = [204, 204, 204, 120]  # #cccccc
LINE = [67, 67, 67, 160]  # #434343
SELECTED_LINE = [0, 0, 0, 255]
PIN = [0, 0, 0, 255]

INCLUDED_LAYER = "included"
OTHER_LAYER = "other"
PICKABLE_LAYERS = (INCLUDED_LAYER, OTHER_LAYER)


def _region_layer(layer_id: str, features: list, fill: list) -> pdk.Layer:
    return pdk.Layer(
        "GeoJsonLayer",
        id=layer_id,
        data={"type": "FeatureCollection", "features": features},
        filled=True,
        stroked=True,
        get_fill_color=fill,
        get_line_color=LINE,
        line_width_min_pixels=0.5,
        pickable=True,
        auto_highlight=True,
        highlight_color=[0, 0, 0, 40],
    )


def build_deck(
    included: list,
    other: list,
    selected_feature: Optional[dict],
    pin: Optional[tuple],
    view: Optional[tuple] = None,
) -> pdk.Deck:
    """`pin` and `view` are (lat, lon); `view` centers the map, else a world view."""
    layers = [
        _region_layer(OTHER_LAYER, other, OTHER_FILL),
        _region_layer(INCLUDED_LAYER, included, INCLUDED_FILL),
    ]
    if selected_feature is not None:
        layers.append(
            pdk.Layer(
                "GeoJsonLayer",
                id="selected",
                data={"type": "FeatureCollection", "features": [selected_feature]},
                filled=False,
                stroked=True,
                get_line_color=SELECTED_LINE,
                line_width_min_pixels=3,
                pickable=False,
            )
        )
    if pin is not None:
        layers.append(
            pdk.Layer(
                "ScatterplotLayer",
                id="pin",
                data=[{"lat": pin[0], "lon": pin[1]}],
                get_position=["lon", "lat"],
                get_fill_color=PIN,
                get_line_color=[255, 255, 255, 255],
                stroked=True,
                line_width_min_pixels=2,
                radius_min_pixels=7,
                radius_max_pixels=7,
                pickable=False,
            )
        )
    if view is not None:
        view_state = pdk.ViewState(latitude=view[0], longitude=view[1], zoom=5)
    else:
        view_state = pdk.ViewState(latitude=30, longitude=-40, zoom=1.2)
    return CompactDeck(
        layers=layers,
        initial_view_state=view_state,
        map_provider="carto",
        map_style="light",
        tooltip={"text": "{region_full_name}\n{region}"},
    )
