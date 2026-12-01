import html
import json
import math
from pathlib import Path
from typing import Any

import pandas as pd
import pydeck as pdk
import streamlit as st

from agent import DEFAULT_CATEGORIES, DEFAULT_TOWN, get_category_stats, run_agent
from export import EXCEL_COLUMNS, save_outputs, to_excel_bytes

BASE_DIR = Path(__file__).resolve().parent
OUTPUTS_DIR = BASE_DIR / "outputs"

PIN_SVG = (
    '<svg class="pin-svg" viewBox="0 0 24 24" width="14" height="14" '
    'fill="none" stroke="currentColor" stroke-width="2.2" '
    'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
    '<path d="M12 21s7-6.2 7-11.5a7 7 0 1 0-14 0C5 14.8 12 21 12 21z"/>'
    '<circle cx="12" cy="9.5" r="2.5"/></svg>'
)

PALETTE: list[list[int]] = [
    [56, 189, 248],   # Sky blue
    [92, 184, 92],    # Green
    [168, 85, 247],   # Purple
    [251, 146, 60],   # Orange
    [244, 114, 182],  # Pink
    [46, 196, 182],   # Teal
    [96, 165, 250],   # Blue
    [52, 211, 153],   # Emerald
    [192, 132, 252],  # Soft violet
    [249, 115, 22],   # Deep orange
    [232, 121, 249],  # Orchid pink
    [125, 211, 252],  # Light cyan-blue
]


def _clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    text = str(value).strip()
    if text.lower() in {"none", "nan", "null"}:
        return ""
    return text


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    if isinstance(value, str) and value.strip().lower() in {"", "none", "nan", "null"}:
        return None
    try:
        num = float(value)
        if not math.isfinite(num):
            return None
        return num
    except (TypeError, ValueError):
        return None


def _build_category_color_map(categories: list[str]) -> dict[str, list[int]]:
    unique_cats = sorted({c for c in categories if c})
    return {
        cat: PALETTE[idx % len(PALETTE)]
        for idx, cat in enumerate(unique_cats)
    }


def _records_to_dataframe(records: list[dict[str, Any]]) -> pd.DataFrame:
    headers = [label for label, _ in EXCEL_COLUMNS]
    if not records:
        return pd.DataFrame(columns=headers)

    rows: list[dict[str, Any]] = []
    for rec in records:
        row: dict[str, Any] = {}
        for label, key in EXCEL_COLUMNS:
            if key in {"rating", "distance_km"}:
                num = _to_float(rec.get(key))
                row[label] = num if num is not None else ""
            else:
                row[label] = _clean_text(rec.get(key))
        rows.append(row)
    return pd.DataFrame(rows, columns=headers)


def _records_to_grid_dataframe(records: list[dict[str, Any]]) -> pd.DataFrame:
    columns = [
        "Business Name",
        "Category",
        "Address",
        "Phone",
        "Website",
        "Rating",
        "Google Category",
        "Distance (km)",
        "latitude",
        "longitude",
        "Maps URL",
    ]
    if not records:
        return pd.DataFrame(columns=columns)

    rows: list[dict[str, Any]] = []
    for rec in records:
        website_str = _clean_text(rec.get("website"))
        rows.append(
            {
                "Business Name": _clean_text(rec.get("business_name")),
                "Category": _clean_text(rec.get("category")),
                "Address": _clean_text(rec.get("address")),
                "Phone": _clean_text(rec.get("phone")),
                "Website": website_str if website_str else None,
                "Rating": _to_float(rec.get("rating")),
                "Google Category": _clean_text(rec.get("google_category")),
                "Distance (km)": _to_float(rec.get("distance_km")),
                "latitude": _to_float(rec.get("latitude")),
                "longitude": _to_float(rec.get("longitude")),
                "Maps URL": _clean_text(rec.get("maps_url")),
            }
        )
    return pd.DataFrame(rows, columns=columns)


def _filter_records(
    records: list[dict[str, Any]],
    selected_category: str,
    search_query: str,
) -> list[dict[str, Any]]:
    needle = search_query.strip().lower()
    filtered: list[dict[str, Any]] = []

    for rec in records:
        cat = _clean_text(rec.get("category"))
        if selected_category != "All" and cat != selected_category:
            continue

        if needle:
            name = _clean_text(rec.get("business_name")).lower()
            addr = _clean_text(rec.get("address")).lower()
            if needle not in name and needle not in addr:
                continue

        filtered.append(rec)

    return filtered


def _extract_center_coords(
    stats: dict[str, Any],
    records: list[dict[str, Any]],
) -> tuple[float | None, float | None]:
    for _, val in stats.items():
        if isinstance(val, dict):
            lat = _to_float(val.get("center_lat"))
            lng = _to_float(val.get("center_lng"))
            if lat is not None and lng is not None:
                return lat, lng

    lats = [v for r in records if (v := _to_float(r.get("latitude"))) is not None]
    lngs = [v for r in records if (v := _to_float(r.get("longitude"))) is not None]
    if lats and lngs:
        return sum(lats) / len(lats), sum(lngs) / len(lngs)
    return None, None


def _format_coords_tag(lat: float | None, lng: float | None) -> str:
    if lat is None or lng is None:
        return ""
    lat_hemi = "N" if lat >= 0 else "S"
    lng_hemi = "E" if lng >= 0 else "W"
    return f"{abs(lat):.3f}° {lat_hemi}, {abs(lng):.3f}° {lng_hemi}"


def _render_styles() -> None:
    st.markdown(
        """
        <style>
        .stApp {
            background-color: #0B1620;
            background-image:
                radial-gradient(circle at 18% 12%, rgba(46, 196, 182, 0.11), transparent 42%),
                radial-gradient(circle at 84% 8%, rgba(255, 183, 3, 0.08), transparent 38%),
                linear-gradient(to right, rgba(148, 163, 184, 0.055) 1px, transparent 1px),
                linear-gradient(to bottom, rgba(148, 163, 184, 0.055) 1px, transparent 1px);
            background-size: auto, auto, 48px 48px, 48px 48px;
        }
        [data-testid="stSidebar"] {
            background-color: #13232F;
            border-right: 1px solid rgba(255, 183, 3, 0.16);
        }
        [data-testid="stSidebar"] hr,
        hr.route-divider {
            border: none;
            border-top: 1.5px dashed rgba(255, 183, 3, 0.36);
            margin: 1rem 0;
        }
        .sidebar-pin-header {
            display: flex;
            align-items: center;
            gap: 0.42rem;
            color: #FFB703;
            font-size: 0.92rem;
            font-weight: 700;
            letter-spacing: 0.04em;
            text-transform: uppercase;
            margin: 0.25rem 0 0.65rem 0;
        }
        .pin-svg {
            flex-shrink: 0;
            display: inline-block;
            vertical-align: middle;
        }
        .hero-box {
            padding: 0.2rem 0 0.85rem 0;
        }
        .hero-title-row {
            display: flex;
            align-items: center;
            gap: 0.55rem;
            flex-wrap: wrap;
        }
        .hero-pin {
            color: #FFB703;
            display: inline-flex;
            align-items: center;
        }
        .hero-pin .pin-svg {
            width: 24px;
            height: 24px;
        }
        .hero-title {
            font-size: clamp(1.5rem, 3.2vw, 2.2rem);
            font-weight: 700;
            line-height: 1.2;
            margin: 0;
            background: linear-gradient(90deg, #FFB703 0%, #2EC4B6 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }
        .hero-meta-row {
            display: flex;
            align-items: center;
            justify-content: space-between;
            flex-wrap: wrap;
            gap: 0.5rem;
            margin-top: 0.35rem;
        }
        .hero-subtitle {
            color: #94A3B8;
            font-size: 0.98rem;
            margin: 0;
        }
        .coords-tag {
            color: #94A3B8;
            font-size: 0.82rem;
            font-family: monospace;
            padding: 0.18rem 0.55rem;
            border-radius: 999px;
            background-color: #13232F;
            border: 1px solid rgba(148, 163, 184, 0.2);
        }
        .kpi-card {
            background-color: #13232F;
            border: 1px solid rgba(148, 163, 184, 0.18);
            border-top: 3px solid #FFB703;
            border-radius: 14px;
            padding: 0.95rem 1.05rem;
            transition: transform 0.16s ease, border-color 0.16s ease;
        }
        .kpi-card:hover {
            transform: translateY(-2px);
            border-color: rgba(255, 183, 3, 0.45);
        }
        .kpi-label {
            color: #94A3B8;
            font-size: 0.72rem;
            font-weight: 600;
            letter-spacing: 0.06em;
            text-transform: uppercase;
            margin-bottom: 0.3rem;
        }
        .kpi-value {
            color: #F8FAFC;
            font-size: clamp(1.25rem, 2vw, 1.55rem);
            font-weight: 700;
            line-height: 1.15;
        }
        .kpi-sub {
            color: #94A3B8;
            font-size: 0.75rem;
            margin-top: 0.25rem;
        }
        .empty-card {
            max-width: 560px;
            margin: 2rem auto 1.2rem auto;
            padding: 1.85rem;
            text-align: center;
            background-color: #13232F;
            border: 1px solid rgba(148, 163, 184, 0.22);
            border-top: 3px solid #FFB703;
            border-radius: 14px;
        }
        .empty-title {
            font-size: 1.3rem;
            font-weight: 700;
            margin-bottom: 0.45rem;
        }
        .empty-desc {
            color: #94A3B8;
            font-size: 0.94rem;
            margin: 0;
        }
        .cat-chip {
            display: inline-flex;
            align-items: center;
            gap: 0.28rem;
            padding: 0.16rem 0.55rem;
            border-radius: 999px;
            font-size: 0.75rem;
            font-weight: 500;
            border: 1px solid transparent;
            margin-bottom: 0.45rem;
        }
        .legend-wrap {
            display: flex;
            flex-wrap: wrap;
            gap: 0.5rem 0.85rem;
            margin-top: 0.65rem;
            font-size: 0.82rem;
        }
        .legend-item {
            display: inline-flex;
            align-items: center;
            gap: 0.35rem;
            background-color: #13232F;
            border: 1px solid rgba(148, 163, 184, 0.16);
            border-radius: 999px;
            padding: 0.18rem 0.55rem;
        }
        .legend-dot {
            width: 9px;
            height: 9px;
            border-radius: 50%;
            display: inline-block;
            flex-shrink: 0;
        }
        .stButton > button[kind="primary"],
        .stDownloadButton > button[kind="primary"] {
            background-color: #FFB703;
            color: #0B1620;
            font-weight: 600;
            border: none;
            border-radius: 10px;
        }
        .stButton > button[kind="primary"]:hover,
        .stDownloadButton > button[kind="primary"]:hover {
            filter: brightness(1.08);
            color: #0B1620;
        }
        .stButton > button[kind="secondary"],
        .stDownloadButton > button[kind="secondary"],
        .stLinkButton > a {
            background-color: #13232F;
            color: #F8FAFC;
            border: 1px solid rgba(148, 163, 184, 0.3);
            border-radius: 10px;
        }
        .stButton > button[kind="secondary"]:hover,
        .stDownloadButton > button[kind="secondary"]:hover,
        .stLinkButton > a:hover {
            border-color: #FFB703;
        }
        .stTabs [data-baseweb="tab-list"] {
            gap: 0.5rem;
            border-bottom: 1px solid rgba(148, 163, 184, 0.18);
        }
        .stTabs [data-baseweb="tab"] {
            border-radius: 8px 8px 0 0;
            padding: 0.5rem 1rem;
        }
        .stTabs [data-baseweb="tab"][aria-selected="true"] {
            color: #FFB703;
            border-bottom: 2.5px solid #FFB703;
        }
        [data-testid="stDataFrame"],
        [data-testid="stTable"] {
            border-radius: 12px;
            overflow: hidden;
            border: 1px solid rgba(148, 163, 184, 0.18);
        }
        .atlas-footer {
            color: #64748B;
            font-size: 0.82rem;
            text-align: center;
            padding: 0.75rem 0 1.25rem 0;
        }
        @media (max-width: 640px) {
            .kpi-card {
                margin-bottom: 0.5rem;
            }
            .empty-card {
                margin: 1.25rem 0.25rem;
                padding: 1.25rem;
            }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_route_divider() -> None:
    st.markdown('<hr class="route-divider" />', unsafe_allow_html=True)


def _sidebar_section_header(title: str) -> None:
    st.markdown(
        f'<div class="sidebar-pin-header">{PIN_SVG}<span>{html.escape(title)}</span></div>',
        unsafe_allow_html=True,
    )


def _render_hero(coords_tag: str) -> None:
    coords_html = (
        f'<span class="coords-tag">{html.escape(coords_tag)}</span>'
        if coords_tag
        else ""
    )
    st.markdown(
        f"""
        <div class="hero-box">
            <div class="hero-title-row">
                <span class="hero-pin">{PIN_SVG}</span>
                <h1 class="hero-title">Location-Based Business Data Scraper Agent</h1>
            </div>
            <div class="hero-meta-row">
                <p class="hero-subtitle">Scrape, clean, map, and export local business listings by town and category.</p>
                {coords_html}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_kpi_cards(records: list[dict[str, Any]], categories_count: int) -> None:
    ratings: list[float] = []
    for rec in records:
        r_val = _to_float(rec.get("rating"))
        if r_val is not None:
            ratings.append(r_val)
    avg_rating_str = f"{sum(ratings) / len(ratings):.1f} ⭐" if ratings else "—"

    distances: list[float] = []
    for rec in records:
        d_val = _to_float(rec.get("distance_km"))
        if d_val is not None:
            distances.append(d_val)
    closest_str = f"{min(distances):.2f}" if distances else "—"

    cols = st.columns(4)
    cards: list[tuple[str, str, str]] = [
        ("Businesses", str(len(records)), ""),
        ("Categories", str(categories_count), ""),
        ("Average rating", avg_rating_str, ""),
        ("Closest to centre", closest_str, "kilometres (km)" if distances else ""),
    ]
    for col, (label, val, sub) in zip(cols, cards):
        with col:
            sub_html = (
                f'<div class="kpi-sub">{html.escape(sub)}</div>' if sub else ""
            )
            st.markdown(
                f"""
                <div class="kpi-card">
                    <div class="kpi-label">{html.escape(label)}</div>
                    <div class="kpi-value">{html.escape(val)}</div>
                    {sub_html}
                </div>
                """,
                unsafe_allow_html=True,
            )


def _render_category_chip(category: str, color_map: dict[str, list[int]]) -> None:
    if not category:
        return
    rgb = color_map.get(category, PALETTE[0])
    r, g, b = rgb[0], rgb[1], rgb[2]
    style = (
        f"color: rgb({r}, {g}, {b}); "
        f"background-color: rgba({r}, {g}, {b}, 0.14); "
        f"border-color: rgba({r}, {g}, {b}, 0.35);"
    )
    st.markdown(
        f'<span class="cat-chip" style="{style}">{PIN_SVG}<span>{html.escape(category)}</span></span>',
        unsafe_allow_html=True,
    )


def _render_category_legend(categories: list[str], color_map: dict[str, list[int]]) -> None:
    active_cats = sorted({c for c in categories if c})
    if not active_cats:
        return
    items: list[str] = []
    for cat in active_cats:
        rgb = color_map.get(cat, PALETTE[0])
        hex_col = f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"
        items.append(
            f'<span class="legend-item">'
            f'<span class="legend-dot" style="background-color:{hex_col};"></span>'
            f'{PIN_SVG}'
            f'<span>{html.escape(cat)}</span>'
            f"</span>"
        )
    st.markdown(
        f'<div class="legend-wrap">{"".join(items)}</div>',
        unsafe_allow_html=True,
    )


def _render_map_section(
    grid_df: pd.DataFrame,
    color_map: dict[str, list[int]],
) -> None:
    if grid_df.empty:
        st.info("No businesses available to plot on the map.")
        return

    coords_df = grid_df.dropna(subset=["latitude", "longitude"]).copy()
    if coords_df.empty:
        st.info("No valid latitude and longitude coordinates available for the current rows.")
        return

    map_rows: list[dict[str, Any]] = []
    for _, row in coords_df.iterrows():
        cat = _clean_text(row.get("Category")) or "Uncategorized"
        rgb = color_map.get(cat, PALETTE[0])
        rating_num = _to_float(row.get("Rating"))
        rating_text = f"{rating_num:.1f} ⭐" if rating_num is not None else "—"
        phone_text = _clean_text(row.get("Phone")) or "—"

        map_rows.append(
            {
                "name": _clean_text(row.get("Business Name")) or "Unnamed",
                "category": cat,
                "rating_text": rating_text,
                "phone_text": phone_text,
                "latitude": float(row["latitude"]),
                "longitude": float(row["longitude"]),
                "color": [rgb[0], rgb[1], rgb[2], 215],
            }
        )

    map_df = pd.DataFrame(map_rows)
    layer = pdk.Layer(
        "ScatterplotLayer",
        data=map_df,
        get_position="[longitude, latitude]",
        get_fill_color="color",
        get_radius=60,
        pickable=True,
        auto_highlight=True,
    )
    view_state = pdk.ViewState(
        latitude=float(map_df["latitude"].mean()),
        longitude=float(map_df["longitude"].mean()),
        zoom=12,
        pitch=0,
    )
    tooltip = {
        "html": (
            "<b>{name}</b><br/>"
            "Category: {category}<br/>"
            "Rating: {rating_text}<br/>"
            "Phone: {phone_text}"
        ),
        "style": {
            "backgroundColor": "#13232F",
            "color": "#F8FAFC",
            "border": "1px solid rgba(255, 183, 3, 0.45)",
        },
    }
    st.pydeck_chart(
        pdk.Deck(
            map_style="dark",
            layers=[layer],
            initial_view_state=view_state,
            tooltip=tooltip,
        ),
        height=420,
        use_container_width=True,
    )
    _render_category_legend(map_df["category"].tolist(), color_map)


def _render_cards_view(
    filtered_records: list[dict[str, Any]],
    color_map: dict[str, list[int]],
) -> None:
    cap = int(st.session_state.get("card_limit", 30))
    visible = filtered_records[:cap]

    for start in range(0, len(visible), 3):
        row_cols = st.columns(3)
        batch = visible[start : start + 3]
        for idx, rec in enumerate(batch):
            with row_cols[idx]:
                with st.container(border=True):
                    name = _clean_text(rec.get("business_name")) or "Unnamed Business"
                    cat = _clean_text(rec.get("category"))
                    rating_val = _to_float(rec.get("rating"))
                    phone = _clean_text(rec.get("phone"))
                    address = _clean_text(rec.get("address"))
                    maps_url = _clean_text(rec.get("maps_url"))

                    st.markdown(f"**{html.escape(name)}**")
                    _render_category_chip(cat, color_map)
                    if rating_val is not None:
                        st.caption(f"Rating: {rating_val:.1f} ⭐")
                    if phone:
                        st.caption(f"Phone: {phone}")
                    if address:
                        st.caption(address)
                    if maps_url:
                        st.link_button("Open in Maps", maps_url, use_container_width=True)

    if len(filtered_records) > cap:
        remaining = len(filtered_records) - cap
        if st.button(f"Show more ({remaining} remaining)"):
            st.session_state["card_limit"] = cap + 30
            st.rerun()


def _render_insights_tab(
    grid_df: pd.DataFrame,
    category_stats: dict[str, dict[str, Any]],
) -> None:
    if grid_df.empty:
        st.info("No business records match the current filter to build charts.")
    else:
        chart_source = grid_df[grid_df["Category"] != ""].copy()
        if not chart_source.empty:
            count_df = (
                chart_source.groupby("Category", as_index=True)["Business Name"]
                .count()
                .rename("Businesses")
            )
            avg_df = (
                chart_source.dropna(subset=["Rating"])
                .groupby("Category", as_index=True)["Rating"]
                .mean()
                .rename("Average Rating")
            )

            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**Businesses per Category**")
                st.bar_chart(count_df, color="#2EC4B6")
            with c2:
                st.markdown("**Average Rating per Category**")
                if avg_df.empty:
                    st.info("No rating data available for these records.")
                else:
                    st.bar_chart(avg_df, color="#FFB703")

    if category_stats:
        stat_rows = [
            {
                "Category": cat,
                "Raw Scraped": s.get("total_raw", 0),
                "Cleaned": s.get("kept", 0),
                "Kept After Cap": s.get("kept_after_cap", 0),
            }
            for cat, s in category_stats.items()
            if not cat.startswith("_")
        ]
        if stat_rows:
            st.markdown("**Per-Category Stats**")
            st.dataframe(pd.DataFrame(stat_rows), use_container_width=True, hide_index=True)
    else:
        st.info("No per-category statistics available.")


def _render_footer() -> None:
    _render_route_divider()
    st.markdown(
        '<div class="atlas-footer">Built with LangGraph, Playwright and Streamlit. Map data from Google Maps listings.</div>',
        unsafe_allow_html=True,
    )


def _execute_agent(
    effective_request: str,
    use_cache: bool,
    write_files: bool,
) -> None:
    st.session_state["card_limit"] = 30
    with st.status("Running agent...", expanded=True) as status_box:
        st.write("Resolving location and categories...")
        try:
            st.write("Scraping or loading cached business listings...")
            result = run_agent(user_request=effective_request, use_cache=use_cache)
            st.write("Cleaning, deduplicating, and filtering results...")

            st.session_state["last_result"] = result
            if write_files:
                saved_paths = save_outputs(result.get("cleaned", []), out_dir=OUTPUTS_DIR)
                st.session_state["saved_paths"] = {
                    k: str(v) for k, v in saved_paths.items()
                }

            run_errors = result.get("errors") or []
            if run_errors and not result.get("cleaned"):
                status_box.update(label="Completed with errors", state="error")
            else:
                status_box.update(label="Agent run complete", state="complete")
        except Exception as exc:
            status_box.update(label="Agent run failed", state="error")
            st.error(f"Could not complete run: {exc}")


def main() -> None:
    st.set_page_config(
        page_title="Location-Based Business Data Scraper Agent",
        layout="wide",
    )
    _render_styles()

    result: dict[str, Any] | None = st.session_state.get("last_result")
    init_records: list[dict[str, Any]] = (result.get("cleaned", []) or []) if result else []
    init_stats: dict[str, Any] = (result.get("stats", {}) or {}) if result else {}
    center_lat, center_lng = _extract_center_coords(init_stats, init_records)
    _render_hero(_format_coords_tag(center_lat, center_lng))

    with st.sidebar:
        _sidebar_section_header("Location & Request")
        user_request = st.text_area(
            "Natural-language request (optional)",
            placeholder='e.g., "gyms and jewellers in Thanjavur"',
            help="Leave blank to use the town and categories selected below.",
            height=85,
        )
        manual_town = st.text_input(
            "Town",
            value=DEFAULT_TOWN,
            help="Used when your request does not specify a town.",
        )

        st.divider()
        _sidebar_section_header("Categories")
        select_all = st.checkbox(
            "Select all categories",
            value=True,
            help="Includes all 18 default business categories when checked.",
        )
        selected_categories = st.multiselect(
            "Business categories",
            options=DEFAULT_CATEGORIES,
            default=DEFAULT_CATEGORIES if select_all else DEFAULT_CATEGORIES[:5],
            disabled=select_all,
            help="Choose specific categories when 'Select all categories' is unchecked.",
        )
        st.caption("Live scraping takes ~1 min per new category; cached ones are instant.")

        st.divider()
        _sidebar_section_header("Run & Export")
        use_cache = st.checkbox(
            "Use cached scrapes when available",
            value=True,
            help="Reuses saved raw results to avoid repeating slow browser scrapes.",
        )
        write_files = st.checkbox(
            "Save CSV, JSON, and XLSX to outputs/",
            value=True,
            help="Writes files to the outputs folder on disk.",
        )
        run_clicked = st.button("Run Agent", type="primary", use_container_width=True)

        if result is not None:
            sb_cleaned: list[dict[str, Any]] = result.get("cleaned", []) or []
            sb_df = _records_to_dataframe(sb_cleaned)
            st.divider()
            _sidebar_section_header("Downloads")
            st.download_button(
                "Download CSV",
                data=sb_df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"),
                file_name="businesses.csv",
                mime="text/csv",
                use_container_width=True,
                key="sb_dl_csv",
            )
            st.download_button(
                "Download JSON",
                data=json.dumps(sb_cleaned, indent=2, ensure_ascii=False).encode("utf-8"),
                file_name="businesses.json",
                mime="application/json",
                use_container_width=True,
                key="sb_dl_json",
            )
            st.download_button(
                "Download Excel (.xlsx)",
                data=to_excel_bytes(sb_cleaned),
                file_name="businesses.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
                key="sb_dl_xlsx",
            )

    if run_clicked:
        effective_request = user_request.strip()
        if not effective_request:
            cats = DEFAULT_CATEGORIES if select_all else (selected_categories or DEFAULT_CATEGORIES[:5])
            town = manual_town.strip() or DEFAULT_TOWN
            effective_request = f"{', '.join(cats)} in {town}"
        _execute_agent(
            effective_request=effective_request,
            use_cache=use_cache,
            write_files=write_files,
        )
        st.rerun()

    if not result:
        st.markdown(
            """
            <div class="empty-card">
                <div class="empty-title">Ready to explore local businesses</div>
                <p class="empty-desc">Load the cached demo dataset or configure a town and categories in the sidebar to begin.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )
        _, mid_col, _ = st.columns([1, 1.4, 1])
        with mid_col:
            if st.button("Load demo data (cached)", type="primary", use_container_width=True):
                demo_request = f"{', '.join(DEFAULT_CATEGORIES)} in {DEFAULT_TOWN}"
                _execute_agent(
                    effective_request=demo_request,
                    use_cache=True,
                    write_files=write_files,
                )
                st.rerun()
        _render_footer()
        return

    cleaned: list[dict[str, Any]] = result.get("cleaned", []) or []
    stats: dict[str, Any] = result.get("stats", {}) or {}
    errors: list[str] = result.get("errors", []) or []
    town_label = _clean_text(result.get("town")) or DEFAULT_TOWN

    category_stats = get_category_stats(stats)
    cross_cat = stats.get("_cross_category", {}) if isinstance(stats.get("_cross_category"), dict) else {}
    cross_removed = int(_to_float(cross_cat.get("removed")) or 0)

    all_cats = sorted(
        {
            cat
            for r in cleaned
            if (cat := _clean_text(r.get("category")))
        }
        | {c for c in category_stats if not c.startswith("_")}
    )
    color_map = _build_category_color_map(all_cats)

    _render_route_divider()
    st.subheader(f"Results — {town_label}")
    _render_kpi_cards(cleaned, categories_count=len(category_stats))
    st.write("")

    grid_df_all = _records_to_grid_dataframe(cleaned)
    _render_map_section(grid_df_all, color_map)

    _render_route_divider()

    f_col1, f_col2, f_col3 = st.columns([1.2, 2, 1.2])
    with f_col1:
        filter_cat = st.selectbox(
            "Category filter",
            options=["All"] + all_cats,
        )
    with f_col2:
        search_query = st.text_input(
            "Search name or address",
            placeholder="Search by business name or address...",
        )
    with f_col3:
        view_mode = st.radio(
            "Display mode",
            options=["Table", "Cards"],
            horizontal=True,
        )

    filtered_records = _filter_records(cleaned, filter_cat, search_query)
    export_df = _records_to_dataframe(cleaned)
    grid_df_filtered = _records_to_grid_dataframe(filtered_records)

    tab_results, tab_insights = st.tabs(["Results", "Insights"])

    with tab_results:
        _render_category_legend(
            all_cats if filter_cat == "All" else [filter_cat],
            color_map,
        )
        st.write("")

        if not filtered_records:
            st.info("No businesses match the current filter or search query.")
        elif view_mode == "Table":
            display_cols = [
                "Business Name",
                "Category",
                "Address",
                "Phone",
                "Website",
                "Rating",
                "Google Category",
                "Distance (km)",
            ]
            st.dataframe(
                grid_df_filtered[display_cols],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "Website": st.column_config.LinkColumn("Website"),
                    "Rating": st.column_config.NumberColumn("Rating", format="%.1f ⭐"),
                    "Phone": st.column_config.TextColumn("Phone"),
                    "Distance (km)": st.column_config.NumberColumn("Distance (km)", format="%.2f km"),
                },
            )
        else:
            _render_cards_view(filtered_records, color_map)

        st.write("")
        dl1, dl2, dl3 = st.columns(3)
        dl1.download_button(
            "Download CSV",
            data=export_df.to_csv(index=False, encoding="utf-8-sig").encode("utf-8-sig"),
            file_name="businesses.csv",
            mime="text/csv",
            use_container_width=True,
            key="main_dl_csv",
        )
        dl2.download_button(
            "Download JSON",
            data=json.dumps(cleaned, indent=2, ensure_ascii=False).encode("utf-8"),
            file_name="businesses.json",
            mime="application/json",
            use_container_width=True,
            key="main_dl_json",
        )
        dl3.download_button(
            "Download Excel (.xlsx)",
            data=to_excel_bytes(cleaned),
            file_name="businesses.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            key="main_dl_xlsx",
        )

        saved_paths = st.session_state.get("saved_paths")
        if saved_paths and write_files:
            st.caption(
                f"Saved locally to: `{saved_paths.get('csv')}`, "
                f"`{saved_paths.get('json')}`, `{saved_paths.get('xlsx')}`"
            )

        if cross_removed > 0:
            st.caption(f"Cross-category duplicates removed: {cross_removed}")

    with tab_insights:
        _render_insights_tab(grid_df_filtered, category_stats=category_stats)

    if errors:
        with st.expander("Notes / Warnings", expanded=False):
            for err in errors:
                st.write(f"- {err}")

    _render_footer()


if __name__ == "__main__":
    main()