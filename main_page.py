"""The data page: where (access map) -> when (dates) -> preview and download."""
from __future__ import annotations

import html
import threading
from concurrent.futures import ThreadPoolExecutor
from time import monotonic
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo, available_timezones

import pandas as pd
import streamlit as st

import access
import app_secrets
import auth
import carpet
import geo
import map_view
import routes
import upgrade
import usage_log
import wt_api

ss = st.session_state
MAX_PULL_DAYS = 731
CUSTOM_SIZE = "Custom size"
IMAGE_SIZES = {  # name -> (width, height) in pixels; None = follow the screen
    "Fit to screen": (None, None),
    "Slide, 16:9 (1600 x 900)": (1600, 900),
    "Wide (2000 x 800)": (2000, 800),
    "Square (1200 x 1200)": (1200, 1200),
    "Document page (1200 x 800)": (1200, 800),
    CUSTOM_SIZE: (1600, 900),
}
FREE_REGION = "CAISO_NORTH"
DEFAULT_END_LAG = timedelta(hours=72)
# Quick date ranges: span back from the end date, both days included. Two years
# is 730-731 days, inside MAX_PULL_DAYS.
QUICK_RANGES = {
    "Past week": pd.DateOffset(weeks=1),
    "Past month": pd.DateOffset(months=1),
    "Past 3 months": pd.DateOffset(months=3),
    "Past 6 months": pd.DateOffset(months=6),
    "Past year": pd.DateOffset(years=1),
    "Past 2 years": pd.DateOffset(years=2),
}


def _range(span: pd.DateOffset, end: date, first: date) -> tuple:
    start = (pd.Timestamp(end) - span).date() + timedelta(days=1)
    return (max(first, start), end)


# --------------------------------------------------------------------------- helpers


def _api(fn, *args, **kwargs):
    """Call wt_api with the session token; an expired/rejected token sends the user to sign in.

    NotFound is passed on (callers treat "no region here" as a normal answer). Any
    other API failure -- no response, rate limit, outage -- is shown as a plain
    message and stops the run. (Data downloads run in a worker thread and handle
    errors in _finish_pull.)
    """
    try:
        return fn(auth.token(), *args, **kwargs)
    except wt_api.BadCredentials:
        auth.require_sign_in("Your session ended. Sign in again to continue where you left off.")
    except wt_api.NotFound:
        raise
    except wt_api.WattTimeError as exc:
        usage_log.show_error(f"The WattTime API request failed: {exc.message}", exc.status)
        st.stop()


def _load_access():
    if "access_df" not in ss:
        ss["access_df"] = access.flatten(_api(wt_api.my_access))
    return ss["access_df"]


def _account_regions(df) -> dict:
    return {s: access.regions(df, s) for s in access.signals(df)}


def _region_display(region: str, name: Optional[str]) -> str:
    return f"{name} ({region})" if name and name != region else region


# --------------------------------------------------------------------------- header


def _header():
    left, right = st.columns([3, 1], vertical_alignment="center")
    left.title("WattTime Historical Data Download")
    with right:
        if auth.is_signed_in():
            st.markdown(
                f"<div style='text-align:right;color:#434343'>Signed in as <b>{html.escape(auth.username())}</b></div>",
                unsafe_allow_html=True,
            )
            if st.button("Sign out", type="tertiary", width="stretch"):
                auth.sign_out()  # clears all of this session's state
                st.rerun()


def _signed_out():
    usage_log.step("landing")
    st.markdown(
        "Find the grid region for any location, see which emissions data your account includes, "
        "and download historical data as a spreadsheet-ready CSV."
    )
    c1, c2, _ = st.columns([1, 1, 3])
    if c1.button("Sign in", type="primary", width="stretch"):
        st.switch_page(routes.page("signin"))
    if c2.button("Create account", width="stretch"):
        st.switch_page(routes.page("register"))
    _about()


def _about():
    """Prototype notes, shown before and after sign-in."""
    with st.expander("About this prototype"):
        st.markdown(
            "- The sign-in screens imitate the WattTime account sign-in. In this prototype your "
            "password passes through this app's server, so use a test account, not your everyday "
            "credentials.\n"
            "- Refreshing the browser signs you out; sessions also end after 30 minutes.\n"
            "- Downloads cover data from our latest model only. Data from earlier models isn't "
            "available here yet.\n"
            "- Fuel mix, solar generation and wind generation can be viewed on the map but not "
            "downloaded yet."
        )


# --------------------------------------------------------------------------- where


def _resolve_point(lat: float, lon: float, signal: str, bsig: str) -> dict:
    try:
        r = _api(wt_api.region_from_loc, lat, lon, bsig)
    except wt_api.NotFound:
        return {"signal": signal, "region": None, "region_name": None, "pin": (lat, lon)}
    return {"signal": signal, "region": r["region"], "region_name": r["region_full_name"], "pin": (lat, lon)}


def _carry_selection(sel: Optional[dict], signal: str, bsig: Optional[str], regions: set) -> Optional[dict]:
    """When the signal changes, keep the place: re-look-up a pin, keep a picked region if it exists."""
    if sel is None or sel["signal"] == signal:
        return sel
    if sel["pin"] is not None and bsig is not None:
        return _resolve_point(*sel["pin"], signal, bsig)
    region = sel["region"]
    shapes = geo.features_by_region(bsig) if bsig else {}
    if region in regions or region in shapes:
        name = shapes[region]["properties"]["region_full_name"] if region in shapes else sel["region_name"]
        return {"signal": signal, "region": region, "region_name": name, "pin": None}
    return None


def _signal_caption(df, signal: str) -> str:
    """Small text under each signal in the list: its code when it has a plain name, and map-only status."""
    parts = [signal] if signal in access.SIGNAL_LABELS else []
    if not access.is_downloadable(df, signal):
        parts.append("map only")
    return " | ".join(parts)


def _where(df) -> Optional[dict]:
    st.subheader("1. Where")
    if access.is_basic_only(df):
        st.info(
            f"Your account currently includes the free {FREE_REGION} region. You can download its data "
            f"now. If your organization is licensed for more, use {UPGRADE_LABEL} to the right of the map."
        )

    signals = access.signals(df)
    # The two main questions in this step get bold, slightly larger labels.
    st.markdown(
        "<style>.st-key-signal [data-testid='stWidgetLabel'] p,"
        ".st-key-coords_text [data-testid='stWidgetLabel'] p"
        "{font-size:1.1rem; font-weight:700;}</style>",
        unsafe_allow_html=True,
    )
    signal_col, map_col, panel_col = st.columns([1.15, 3, 1.85])

    with signal_col:
        with st.container(border=True):
            signal = st.radio(
                "Data signal",
                signals,
                format_func=lambda s: access.SIGNAL_LABELS.get(s, s),
                captions=[_signal_caption(df, s) for s in signals],
                key="signal",
            )
    regions_by_signal = _account_regions(df)
    regions = regions_by_signal[signal]
    bsig = geo.boundary_signal_for(signal, regions_by_signal)
    ss["sel"] = _carry_selection(ss.get("sel"), signal, bsig, regions)
    if bsig is not None:
        _handle_map_pick(signal)

    with map_col:
        with st.form("coords", border=False):
            c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
            text = c1.text_input(
                "Find the grid region for a location",
                placeholder="Latitude, longitude -- for example 41.48, -73.19",
                disabled=bsig is None,
                key="coords_text",
            )
            go = c2.form_submit_button("Drop pin", width="stretch", disabled=bsig is None)
        if go:
            try:
                lat, lon = geo.parse_coordinates(text)
            except geo.CoordinateError as exc:
                usage_log.show_error(str(exc))
            else:
                ss["sel"] = _resolve_point(lat, lon, signal, bsig)
                ss["view"] = (lat, lon)
                _reset_pickers(signal)
                usage_log.step("pin_dropped")

    sel = ss.get("sel")
    with map_col:
        if bsig is None:
            st.warning("Map outlines aren't available for this signal. Choose a region from the list below.")
            split = geo.Split([], [], sorted(regions))
        else:
            split = geo.split_by_access(bsig, regions)
            shapes = geo.features_by_region(bsig)
            selected_feature = shapes.get(sel["region"]) if sel and sel["region"] else None
            deck = map_view.build_deck(
                split.included, split.other, selected_feature, sel["pin"] if sel else None, ss.get("view")
            )
            st.pydeck_chart(
                deck, on_select="rerun", selection_mode="single-object", key=_map_key(signal), height=520
            )
            st.markdown(
                "<span style='display:inline-block;width:12px;height:12px;background:#fbd20b;"
                "border:1px solid #434343'></span> Included in your account &nbsp;&nbsp;"
                "<span style='display:inline-block;width:12px;height:12px;background:#cccccc;"
                "border:1px solid #434343'></span> Available with a license",
                unsafe_allow_html=True,
            )
        if split.no_shape:
            labels = {r: _region_display(r, _region_name(df, signal, r)) for r in split.no_shape}
            key = f"noshape_{signal}"

            def _on_pick():
                pick = ss[key]
                if pick is not None:
                    ss["sel"] = {"signal": signal, "region": pick, "region_name": _region_name(df, signal, pick), "pin": None}
                    ss["map_gen"] = ss.get("map_gen", 0) + 1  # forget the map's last click
                    ss["_last_pick"] = None
                    usage_log.step("region_listed_picked")

            st.selectbox(
                f"Also in your account, without a map outline ({len(split.no_shape)})",
                [None] + split.no_shape,
                format_func=lambda r: "Choose a region..." if r is None else labels[r],
                key=key,
                on_change=_on_pick,
            )

    with panel_col:
        choice = _result_panel(df, signal, ss.get("sel"), regions, split)
        _upgrade_button()
    return choice


def _region_name(df, signal: str, region: str) -> Optional[str]:
    names = df.loc[(df["signal_type"] == signal) & (df["region"] == region), "region_name"]
    return names.iloc[0] if len(names) else None


def _map_key(signal: str) -> str:
    """The map widget's key. Its generation goes up when a pin or the region list
    sets the region, giving a fresh map with no remembered click, so clicking the
    previously clicked region again registers as a new pick."""
    return f"map_{signal}_{ss.get('map_gen', 0)}"


def _reset_pickers(signal: str) -> None:
    """After a pin drop: fresh map (no remembered click) and an empty region list."""
    ss["map_gen"] = ss.get("map_gen", 0) + 1
    ss["_last_pick"] = None
    ss[f"noshape_{signal}"] = None


def _handle_map_pick(signal: str) -> None:
    """Apply a map click before the map is drawn, so one rerun shows the new outline.

    The map widget's click state is in session state at the start of the rerun the
    click triggered. Drawing first and reacting afterwards needed a second rerun,
    which sent the whole map twice. A pick is applied only when it changes, so a
    later pin drop isn't overridden by the old click still held in that state.
    """
    state = ss.get(_map_key(signal))
    if state is None:
        return
    objects = state["selection"]["objects"]
    picked = None
    for layer in map_view.PICKABLE_LAYERS:
        if objects.get(layer):
            picked = objects[layer][0]["properties"]
    if picked is None:
        ss["_last_pick"] = None
        return
    key = (signal, picked["region"])
    if ss.get("_last_pick") == key:
        return
    ss["_last_pick"] = key
    ss["sel"] = {"signal": signal, "region": picked["region"], "region_name": picked["region_full_name"], "pin": None}
    ss[f"noshape_{signal}"] = None  # the region list no longer shows the current choice
    usage_log.step("region_clicked")


def _result_panel(df, signal: str, sel: Optional[dict], regions: set, split) -> Optional[dict]:
    with st.container(border=True):
        if sel is None:
            st.markdown("**Choose a place**")
            st.write("Click a region on the map, or enter coordinates above to drop a pin.")
            return None
        if sel["pin"] is not None:
            st.caption(f"Pin at {sel['pin'][0]:.4f}, {sel['pin'][1]:.4f}")
        if sel["region"] is None:
            st.markdown("**No region found**")
            msg = f"No grid region on the map covers this point for {access.signal_label(signal)}."
            if split.no_shape:
                msg += " Some regions in your account have no map outline; check the list under the map."
            st.write(msg)
            return None

        label = _region_display(sel["region"], sel["region_name"])
        if sel["region"] not in regions:
            usage_log.step("region_not_included")
            st.markdown(f"**{label}**")
            st.warning("Not included in your account for this signal.")
            st.write(f"If your organization's license covers it, use **{UPGRADE_LABEL}** below.")
            return None

        usage_log.step("region_included")
        st.markdown(f"**{label}**")
        st.success("Included in your account.")
        if not access.is_downloadable(df, signal):
            st.write("This signal can be viewed on the map but not downloaded in this tool yet.")
            return None
        cov = access.historical_coverage(df, signal, sel["region"])
        if cov is None:
            st.write("No historical data is listed for this region and signal.")
            return None
        end_txt = "the present" if cov.end is None else f"{cov.end:%b %d, %Y}"
        st.write(f"Historical data from our latest model available {cov.start:%b %d, %Y} to {end_txt}.")
        return {**sel, "coverage": cov}


# --------------------------------------------------------------------------- upgrade

UPGRADE_LABEL = "Request permissions upgrade"


UPGRADE_DESCRIPTION = (
    "If you think your organization has a license for more regions or data signals, click here "
    "to request that your account be upgraded to match the license."
)
# Brand yellow with black text so the button stands apart from the black primary buttons.
_UPGRADE_CSS = (
    "<style>.st-key-upgrade_box button, .st-key-upgrade_box a {"
    "background:#fbd20b !important; color:#000000 !important; border-color:#fbd20b !important;}"
    ".st-key-upgrade_box button:hover, .st-key-upgrade_box a:hover {"
    "background:#fddd00 !important; border-color:#000000 !important;}</style>"
)


def _upgrade_button() -> None:
    """One-click request through the Apps Script endpoint; prefilled email if that isn't set up or fails."""
    url, key = app_secrets.get("UPGRADE_REQUEST_URL"), app_secrets.get("UPGRADE_REQUEST_KEY")
    email = app_secrets.get("UPGRADE_REQUEST_EMAIL")
    mailto = upgrade.mailto_link(email, auth.username()) if email else None
    st.markdown(_UPGRADE_CSS, unsafe_allow_html=True)

    if ss.get("upgrade_sent_at"):
        st.success(f"Upgrade request sent ({ss['upgrade_sent_at']}).")
        st.caption("Sign out and back in to see any new access.")
        return

    with st.container(key="upgrade_box"):
        if not (url and key):
            if mailto is None:
                st.button(UPGRADE_LABEL, width="stretch", disabled=True)
                st.caption("Upgrade requests aren't set up on this server yet.")
                return
            st.link_button(UPGRADE_LABEL, mailto, width="stretch")
            st.caption(UPGRADE_DESCRIPTION + " This opens an email in your mail program; send it to finish.")
            return
        clicked = st.button(UPGRADE_LABEL, width="stretch")
    st.caption(UPGRADE_DESCRIPTION)
    if not clicked:
        return
    try:
        with st.spinner("Sending..."):
            upgrade.send_request(url, key, auth.username())
    except upgrade.RequestNotSent as exc:
        if mailto is None:
            usage_log.show_error(f"The request couldn't be sent: {exc}. Please try again later.")
            return
        usage_log.show_error(f"The request couldn't be sent: {exc}. You can send it by email instead.")
        st.link_button("Open email request", mailto, width="stretch")
        return
    ss["upgrade_sent_at"] = datetime.now(timezone.utc).strftime("%b %d, %H:%M UTC")
    usage_log.step("upgrade_requested")
    st.rerun()


# --------------------------------------------------------------------------- when + data


def _timezone_for(region: str) -> str:
    tz = carpet.region_timezone(region)
    if tz:
        return tz
    st.warning("We don't know this region's local time zone. Choose one so dates and times line up.")
    return st.selectbox("Time zone", sorted(available_timezones()), index=None, placeholder="Choose a time zone")


def _when_and_data(df, choice: dict) -> None:
    st.subheader("2. When")
    signal, region, cov = choice["signal"], choice["region"], choice["coverage"]
    tz = _timezone_for(region)
    if not tz:
        return
    now_local = datetime.now(ZoneInfo(tz))
    today_local = now_local.date()
    last = min(cov.end or today_local, today_local)
    first = cov.start
    # Default and quick ranges end 72 hours ago: the newest hours of some signals
    # (e.g. AOER) aren't published yet. "Past week" ends today; any later date can
    # still be picked by hand.
    lagged_end = max(first, min(last, (now_local - DEFAULT_END_LAG).date()))
    date_key = f"dates_{signal}_{region}"
    pill_key = f"quick_{signal}_{region}"
    # Streamlit forgets a widget's value once it is off screen (e.g. while another
    # region is selected). Keep a copy so coming back restores the same dates.
    saved_key = f"_saved_dates_{signal}_{region}"
    if date_key not in ss:
        if saved_key in ss:
            ss[date_key], ss[pill_key] = ss[saved_key]
        else:  # first visit: the default range is "Past month"
            ss[date_key] = _range(QUICK_RANGES["Past month"], lagged_end, first)
            ss[pill_key] = "Past month"

    def _apply_quick():
        # The chosen range stays highlighted. Clicking it again deselects it and
        # leaves the dates as they are.
        name = ss[pill_key]
        if name is not None:
            end = last if name == "Past week" else lagged_end
            ss[date_key] = _range(QUICK_RANGES[name], end, first)

    def _dates_edited():
        ss[pill_key] = None  # hand-picked dates no longer match a quick range

    # The selected range in brand yellow, so it reads clearly as the active choice.
    st.markdown(
        "<style>[class*='st-key-quick_'] button[aria-pressed='true'],"
        "[class*='st-key-quick_'] button[aria-checked='true']"
        "{background:#fbd20b !important; border-color:#000000 !important; color:#000000 !important;}</style>",
        unsafe_allow_html=True,
    )
    st.pills("Quick ranges", list(QUICK_RANGES), key=pill_key, on_change=_apply_quick)
    st.caption("Ranges other than the past week end 3 days ago, since the newest data may not be published yet.")
    picked = st.date_input(
        f"Dates (local time, {tz})", min_value=first, max_value=last, key=date_key, width=360,
        on_change=_dates_edited,
    )
    ss[saved_key] = (picked, ss[pill_key])
    if not isinstance(picked, tuple) or len(picked) != 2:
        st.caption("Choose an end date.")
        return
    start_d, end_d = picked
    if (end_d - start_d).days + 1 > MAX_PULL_DAYS:
        usage_log.show_error("Choose at most two years at a time.")
        return

    if st.button("Get data", type="primary"):
        _start_pull(signal, region, choice["region_name"], tz, start_d, end_d, ss[pill_key] or "custom")

    job = ss.get("job")
    result = ss.get("result")
    here = (signal, region)
    job_here = job is not None and job["key"] == here
    result_here = result is not None and (result["signal"], result["region"]) == here
    if not (job_here or result_here):
        return

    if job_here and job["future"].done():
        _finish_pull()
        job_here = False
        result = ss.get("result")
        if result is None or (result["signal"], result["region"]) != here:
            return

    # Section 3 needs the data's units and interval length. While downloading, they
    # come from the first chunk's meta; until it lands, only the progress bar shows.
    meta = job["progress"]["meta"] if job_here else result["meta"]
    if job_here:
        _pull_progress(meta_shown=meta is not None)
    if meta is None:
        return
    units, minutes, res_label = _display_options(signal, meta)
    if not job_here:
        _preview(result, units, minutes, res_label)


# Downloads run in a worker thread so the page stays usable while they load:
# changing a widget reruns the page script, which would cancel a download made
# inside the script run. The worker gets the token and a plain dict for progress
# and never touches Streamlit.
_PULLS = ThreadPoolExecutor(max_workers=8, thread_name_prefix="pull")


def _request_window(tz: str, start_d: date, end_d: date) -> tuple:
    """UTC (start, end) covering whole local days start_d..end_d.

    The API's end bound is inclusive on point_time (interval start), so the end is
    one second before the next local midnight. That second is subtracted in UTC: on
    a day whose clocks fall back at midnight (e.g. America/Santiago), subtracting
    on the local clock would land on the first 23:59:59 and miss the repeated hour.
    """
    zone = ZoneInfo(tz)
    start = datetime.combine(start_d, time(0, 0), zone).astimezone(timezone.utc)
    next_midnight = datetime.combine(end_d + timedelta(days=1), time(0, 0), zone).astimezone(timezone.utc)
    return start, next_midnight - timedelta(seconds=1)


def _start_pull(signal, region, region_name, tz, start_d: date, end_d: date, quick_range: str) -> None:
    start, end = _request_window(tz, start_d, end_d)
    end = min(end, datetime.now(timezone.utc))
    old = ss.get("job")
    if old is not None:  # one download per session: a new one replaces the last
        old["cancel"].set()
        old["future"].cancel()  # drops it if it hasn't started yet
    cancel = threading.Event()
    progress = {"done": 0, "total": 0, "meta": None}

    def report(i, n):
        progress["done"], progress["total"] = i, n

    def first_meta(meta):
        progress["meta"] = meta

    future = _PULLS.submit(
        wt_api.historical, auth.token(), region, signal, start, end, report, first_meta, cancel
    )
    ss["job"] = {
        "key": (signal, region),
        "future": future,
        "cancel": cancel,
        "progress": progress,
        "params": {"signal": signal, "region": region, "region_name": region_name,
                   "tz": tz, "start": start_d, "end": end_d},
        "started": monotonic(),
        "quick_range": quick_range,
    }
    ss.pop("result", None)


@st.fragment(run_every=0.5)
def _pull_progress(meta_shown: bool) -> None:
    """Redraws only the progress bar every half second. Reruns the whole page when
    the first chunk's meta arrives (to show section 3) and when the download ends."""
    job = ss.get("job")
    if job is None:
        return
    if job["future"].done() or (not meta_shown and job["progress"]["meta"] is not None):
        st.rerun(scope="app")
    p = job["progress"]
    frac = p["done"] / p["total"] if p["total"] else 0.0
    label = f"Getting data... {p['done']} of {p['total']}" if p["total"] else "Getting data..."
    st.progress(frac, text=label)


def _finish_pull() -> None:
    job = ss.pop("job")
    try:
        res = job["future"].result()
    except wt_api.BadCredentials:
        auth.require_sign_in("Your session ended. Sign in again to continue where you left off.")
    except wt_api.Forbidden:
        usage_log.show_error("Your account doesn't include this data. Choose another region or request access.")
        return
    except wt_api.WattTimeError as exc:
        usage_log.show_error(f"The data request failed: {exc.message}", exc.status)
        return
    p = job["params"]
    usage_log.step(
        "data_pulled", once=False,
        date_range_days=(p["end"] - p["start"]).days + 1,
        quick_range=job["quick_range"],
        download_seconds=round(monotonic() - job["started"], 1),
        download_chunks=job["progress"]["total"],
    )
    ss["result"] = {
        **p, "frame": carpet.to_frame(res.points, p["tz"]), "meta": res.meta, "warnings": res.warnings,
    }


def _display_options(signal: str, meta: dict) -> tuple:
    """Section 3: units and time resolution, choosable while the rest of the data loads.

    Returns (units, minutes, resolution label). Options come from the data's own
    meta: its units and interval length.
    """
    st.subheader("3. Units and time resolution")
    period_s = int(meta["data_point_period_seconds"])
    c_units, c_res, _ = st.columns([1, 1, 2])
    units = c_units.selectbox(
        "Units", carpet.unit_choices(meta["units"]), format_func=carpet.unit_label,
        key=f"units_{meta['units']}",
    )
    res_options = carpet.resolution_choices(period_s)
    res_label = c_res.selectbox("Time resolution", list(res_options), key=f"resolution_{period_s}")
    minutes = res_options[res_label]
    st.caption("These apply to the summary, the chart and the CSV download.")
    if minutes * 60 > period_s and signal == "co2_moer":
        st.caption(
            "Averages blend zero and non-zero readings, so averaged values can be lower than any "
            "single non-zero reading, and fewer intervals are exactly zero."
        )
    return units, minutes, res_label


def _preview(result: dict, units: str, minutes: int, res_label: str) -> None:
    st.subheader("4. Preview and download")
    df = result["frame"]
    if df.empty or df["value"].isna().all():  # no rows, or rows with no values
        st.info("No data is available for these dates.")
        return
    meta = result["meta"]
    api_units = meta["units"]
    period_s = int(meta["data_point_period_seconds"])
    model_date = meta["model"]["date"] if meta.get("model") else ""
    signal, region = result["signal"], result["region"]
    _coverage_notes(result, period_s)
    df = carpet.convert_units(carpet.resample(df, minutes, period_s), api_units, units)
    unit_txt = carpet.unit_label(units)
    # Values under 10 (e.g. metric tons/MWh) need decimals to be readable.
    fmt = "{:,.0f}" if df["value"].abs().max() >= 10 else "{:,.3f}"

    grid = carpet.carpet_grid(df, minutes, res_label)
    name = access.SIGNAL_LABELS.get(signal, signal)

    c_style, c_size, c_w, c_h = st.columns([1.3, 1.3, 0.7, 0.7], vertical_alignment="bottom")
    style = carpet.STYLE_CLEAN_TO_DIRTY
    if signal in carpet.EMISSIONS_SIGNALS:
        style = c_style.radio("Color scale", carpet.STYLES, horizontal=True, key="carpet_style")
    size_name = c_size.selectbox("Image size", list(IMAGE_SIZES), key="carpet_size")
    width, height = IMAGE_SIZES[size_name]
    if size_name == CUSTOM_SIZE:
        width = c_w.number_input("Width (px)", 400, 4000, 1600, step=100, key="carpet_w")
        height = c_h.number_input("Height (px)", 300, 3000, 900, step=100, key="carpet_h")

    fig = carpet.carpet_figure(
        grid, name, _region_display(region, result["region_name"]), result["tz"], units, signal, style
    )
    stem = f"{signal}_{region}_{result['start']:%Y-%m-%d}_{result['end']:%Y-%m-%d}_{minutes}min_{units}"
    if width is None:
        # Fit to screen: export what is on screen, at 2x for sharp text.
        export = {"format": "png", "filename": stem, "scale": 2}
        st.plotly_chart(fig, width="stretch", config={"toImageButtonOptions": export, "displaylogo": False})
        note = "Saves the chart as shown, at double resolution."
    else:
        # Fixed size: show the chart at exactly the size it will be saved, so the
        # layout seen here is the layout in the file. Wide sizes scroll sideways.
        fig.update_layout(width=width, height=height)
        export = {"format": "png", "filename": stem, "width": width, "height": height, "scale": 1}
        with st.container(horizontal=True):
            st.plotly_chart(fig, width="content", config={"toImageButtonOptions": export, "displaylogo": False})
        note = f"Saves a {width} x {height} pixel image, laid out exactly as shown."
    # Stats sit directly under the chart (controls above it), so one screenshot
    # can take in chart and numbers without the selectors.
    _stats(carpet.summarize(df, signal), unit_txt, fmt)
    st.caption(f"To save the chart as an image, use the camera icon at the top right of the chart. {note}")
    csv = carpet.csv_frame(df, region, signal, units, model_date).to_csv(index=False)
    st.download_button(
        "Download data (CSV)",
        csv,
        file_name=f"{stem}.csv",
        mime="text/csv",
        type="primary",
        on_click=lambda: usage_log.step(
            "csv_downloaded", once=False, units=units, resolution=res_label,
            color_style=style if signal in carpet.EMISSIONS_SIGNALS else "",
        ),
    )
    st.caption(
        f"{len(df):,} rows. Times are given in UTC and in local time ({result['tz']}); "
        "each time marks the start of its interval."
    )


def _coverage_notes(result: dict, period_s: int) -> None:
    """Say plainly when the data stops before the chosen end, and pass on API warnings,
    so a short download doesn't look like a dropped row."""
    tz = ZoneInfo(result["tz"])
    last_start = result["frame"]["point_time_local"].max()
    wanted_end = datetime.combine(result["end"] + timedelta(days=1), time(0, 0), tz)
    if last_start + timedelta(seconds=period_s) < wanted_end:
        st.info(
            f"The data ends at {last_start:%b %d, %Y %H:%M} local time, before the end of the "
            "dates you chose. Later data isn't available yet."
        )
    for w in result["warnings"]:
        if w.get("type") != "END_TIME":  # we cap the request at the current time ourselves
            st.warning(w["message"])


def _stats(s: carpet.Summary, unit_txt: str, fmt: str) -> None:
    cols = st.columns(6 if s.zero_share is not None else 5)
    cols[0].metric(f"Highest ({unit_txt})", fmt.format(s.highest))
    cols[1].metric(f"Lowest ({unit_txt})", fmt.format(s.lowest))
    cols[2].metric(f"Average ({unit_txt})", fmt.format(s.mean))
    i = 3
    if s.zero_share is not None:
        cols[i].metric(
            "Time at zero", f"{s.zero_share:.1%}",
            help="Share of intervals, at the chosen time resolution, with a marginal rate of zero",
        )
        i += 1
    if s.cleanest_hour:
        cols[i].metric("Cleanest hour", s.cleanest_hour, help="Lowest average, local time")
        cols[i + 1].metric("Dirtiest hour", s.dirtiest_hour, help="Highest average, local time")


# --------------------------------------------------------------------------- page


def render():
    _header()
    if not auth.is_signed_in():
        if auth.session_expired():
            auth.require_sign_in("Your session timed out after 30 minutes. Sign in again to continue.")
        _signed_out()
        return
    usage_log.step("signed_in_main")
    _about()
    df = _load_access()
    choice = _where(df)
    if choice is not None:
        _when_and_data(df, choice)
