import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, TypedDict

from dotenv import load_dotenv
from langchain_core.runnables import RunnableConfig
from langchain_groq import ChatGroq
from langgraph.graph import END, StateGraph
from pydantic import BaseModel, Field

import api_source
from cleaner import clean_and_filter, clean_business_name, geocode_location

load_dotenv()

DEFAULT_TOWN = "Thanjavur, Tamil Nadu"
DEFAULT_CATEGORIES = [
    "Gyms",
    "Jewellery shops",
    "Restaurants",
    "Hospitals",
    "Pharmacies",
    "Hotels",
    "Banks",
    "Furniture stores",
    "Supermarkets",
    "Clothing stores",
    "Electronics shops",
    "Bakeries",
    "Cafes",
    "Salons",
    "Schools",
    "Petrol pumps",
    "Mobile shops",
    "Bookstores",
]
QUICK_DEFAULTS = [
    "Gyms",
    "Jewellery shops",
    "Restaurants",
    "Hospitals",
    "Pharmacies",
]
SCRAPE_LIMIT = 15
API_MAX_CATEGORIES = 6
KEEP_PER_CATEGORY = 10
RADIUS_KM = 8
CACHE_DIR = "cache"
SCRAPE_TIMEOUT_S = 300
DEFAULT_MODEL = "openai/gpt-oss-20b"

# Keyword -> category, used when the LLM call fails or categories aren't explicitly matched.
KEYWORD_MAP = {
    "gym": "Gyms",
    "fitness": "Gyms",
    "jewel": "Jewellery shops",
    "gold": "Jewellery shops",
    "restaurant": "Restaurants",
    "food": "Restaurants",
    "hotel": "Hotels",
    "hospital": "Hospitals",
    "clinic": "Hospitals",
    "pharmac": "Pharmacies",
    "medical shop": "Pharmacies",
    "chemist": "Pharmacies",
    "bank": "Banks",
    "furniture": "Furniture stores",
    "sofa": "Furniture stores",
    "supermarket": "Supermarkets",
    "grocery": "Supermarkets",
    "cloth": "Clothing stores",
    "garment": "Clothing stores",
    "electronic": "Electronics shops",
    "bakery": "Bakeries",
    "cafe": "Cafes",
    "coffee": "Cafes",
    "salon": "Salons",
    "beauty": "Salons",
    "school": "Schools",
    "petrol": "Petrol pumps",
    "fuel": "Petrol pumps",
    "mobile": "Mobile shops",
    "book": "Bookstores",
}

BASE_DIR = Path(__file__).resolve().parent
SCRAPER_SCRIPT = BASE_DIR / "scraper.py"


class ParsedRequest(BaseModel):
    town: str = Field(..., description="Target town with state, e.g. 'Thanjavur, Tamil Nadu'")
    categories: list[str] = Field(
        ..., description="Clean list of requested business categories"
    )


class AgentState(TypedDict):
    user_request: str
    town: str
    categories: list[str]
    raw_by_category: dict[str, list[dict[str, Any]]]
    cleaned: list[dict[str, Any]]
    stats: dict[str, Any]
    errors: list[str]


def _log(message: str) -> None:
    print(message, flush=True)


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _normalize_town(town: str) -> str:
    """Drop a trailing country so cache files and geocoding stay consistent."""
    cleaned = re.sub(r"\s+", " ", town).strip().strip(",")
    cleaned = re.sub(r",?\s*India$", "", cleaned, flags=re.IGNORECASE).strip().strip(",")
    return cleaned or DEFAULT_TOWN


def _dedupe_categories(categories: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for cat in categories:
        cleaned = cat.strip()
        key = cleaned.lower()
        if cleaned and key not in seen:
            seen.add(key)
            result.append(cleaned)
    return result


def _keyword_fallback(user_request: str) -> tuple[str, list[str]]:
    """Simple non-LLM parse: match keywords to categories, guess town after 'in'."""
    text = user_request.lower()
    categories: list[str] = []
    for keyword, category in KEYWORD_MAP.items():
        if keyword in text and category not in categories:
            categories.append(category)

    town = DEFAULT_TOWN
    match = re.search(r"\bin\s+([A-Za-z][A-Za-z ,]+)$", user_request.strip())
    if match:
        town = _normalize_town(match.group(1))

    return town, categories or list(QUICK_DEFAULTS)


def _parse_with_groq(user_request: str) -> ParsedRequest:
    api_key = os.getenv("GROQ_API_KEY")
    if not api_key:
        raise RuntimeError("GROQ_API_KEY is not set.")

    model_name = os.getenv("GROQ_MODEL", DEFAULT_MODEL)
    _log(f"[INFO] Calling Groq model '{model_name}'...")
    llm = ChatGroq(
        model=model_name,
        temperature=0,
        api_key=api_key,
        timeout=20,
        max_retries=1,
    )
    structured_llm = llm.with_structured_output(ParsedRequest)

    prompt = (
        "Extract the target town (with state, e.g. 'Thanjavur, Tamil Nadu') "
        "and a clean list of business categories from the user's request.\n"
        "Rules:\n"
        "- Never add categories the user did not ask for.\n"
        "- Expand shorthand cleanly (e.g. 'jewellers' -> 'Jewellery shops', 'gym' -> 'Gyms').\n"
        "- If no town is mentioned, return an empty string for town.\n"
        "- If no categories are mentioned, return an empty list for categories.\n\n"
        f"User request: {user_request}"
    )
    return structured_llm.invoke(prompt)


def resolve_location(state: AgentState) -> AgentState:
    _log("[INFO] Node: resolve_location")
    errors = list(state.get("errors", []))
    user_request = (state.get("user_request") or "").strip()

    if not user_request:
        errors.append("Empty request; using default town and quick default categories.")
        _log(f"[INFO] Using defaults: {DEFAULT_TOWN} | {QUICK_DEFAULTS}")
        return {
            **state,
            "town": DEFAULT_TOWN,
            "categories": list(QUICK_DEFAULTS),
            "errors": errors,
        }

    try:
        parsed = _parse_with_groq(user_request)
        town = _normalize_town(parsed.town) if parsed.town.strip() else DEFAULT_TOWN
        categories = _dedupe_categories(parsed.categories)

        if not parsed.town.strip():
            errors.append(f"No town found in request; defaulted to '{DEFAULT_TOWN}'.")
        if not categories:
            categories = list(QUICK_DEFAULTS)
            errors.append("No categories found in request; using quick default categories.")
    except Exception as exc:
        town, categories = _keyword_fallback(user_request)
        errors.append(f"LLM parsing failed ({exc}); used keyword fallback.")
        _log(f"[WARN] LLM failed, using keyword fallback: {exc}")

    _log(f"[INFO] Town: {town} | Categories: {categories}")
    return {**state, "town": town, "categories": categories, "errors": errors}


def _scrape_single_category(
    category: str, town: str, output_file: Path
) -> list[dict[str, Any]]:
    cmd = [
        sys.executable,
        str(SCRAPER_SCRIPT),
        "--category",
        category,
        "--location",
        town,
        "--max-results",
        str(SCRAPE_LIMIT),
        "--output",
        str(output_file),
    ]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
    )

    timed_out = threading.Event()

    def _kill() -> None:
        timed_out.set()
        proc.kill()

    timer = threading.Timer(SCRAPE_TIMEOUT_S, _kill)
    tail: deque[str] = deque(maxlen=15)
    timer.start()
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            if line:
                print(f"    {line}", flush=True)
                tail.append(line)
        proc.wait()
    finally:
        timer.cancel()

    if timed_out.is_set():
        raise RuntimeError(f"timed out after {SCRAPE_TIMEOUT_S}s")
    if proc.returncode != 0:
        raise RuntimeError((" | ".join(tail) or "Unknown subprocess error")[-300:])

    if not output_file.exists():
        return []

    records = json.loads(output_file.read_text(encoding="utf-8"))
    if not records:
        output_file.unlink(missing_ok=True)
    return records


def scrape_businesses(state: AgentState, config: RunnableConfig) -> AgentState:
    _log("[INFO] Node: scrape_businesses")
    use_cache = bool((config.get("configurable") or {}).get("use_cache", True))
    cache_dir = BASE_DIR / CACHE_DIR
    cache_dir.mkdir(parents=True, exist_ok=True)

    backend = (os.getenv("SCRAPE_BACKEND") or "playwright").strip().lower()
    if backend not in {"playwright", "api"}:
        backend = "playwright"
    _log(f"[INFO] Backend: {backend}")

    town = state["town"]
    categories = list(state["categories"])
    if backend == "api" and len(categories) > API_MAX_CATEGORIES:
        categories = categories[:API_MAX_CATEGORIES]
        errors = list(state.get("errors", []))
        errors.append(
            f"API backend limited to first {API_MAX_CATEGORIES} categories."
        )
    else:
        errors = list(state.get("errors", []))

    town_slug = _slugify(town)
    raw_by_category: dict[str, list[dict[str, Any]]] = {}
    scraped_live = False

    api_coords: tuple[float | None, float | None] | None = None
    if backend == "api":
        try:
            lat, lng = geocode_location(town)
            if lat is None or lng is None:
                raise RuntimeError(f"Could not geocode '{town}'")
            api_coords = (float(lat), float(lng))
        except Exception as exc:
            api_coords = (None, None)
            errors.append(f"Geocoding failed for '{town}': {exc}")
            _log(f"[WARN] Geocoding failed for '{town}': {exc}")

    for category in categories:
        cat_slug = _slugify(category)
        cache_file = cache_dir / f"{town_slug}_{cat_slug}_raw.json"

        if use_cache and cache_file.exists():
            try:
                cached_records = json.loads(cache_file.read_text(encoding="utf-8"))
                raw_by_category[category] = cached_records
                _log(f"[INFO] '{category}': loaded {len(cached_records)} records from cache")
                continue
            except Exception as exc:
                errors.append(
                    f"Failed reading cache for '{category}' ({exc}); re-scraping."
                )

        if backend == "playwright" and scraped_live:
            pause = random.uniform(3.0, 6.0)
            _log(f"[INFO] Pausing {pause:.1f}s before next category...")
            time.sleep(pause)

        _log(f"[INFO] Scraping '{category}' in {town}...")
        try:
            if backend == "api":
                assert api_coords is not None
                lat, lng = api_coords
                if lat is None or lng is None:
                    raise RuntimeError(f"Missing coordinates for '{town}'")
                records = api_source.search_category(
                    category=category,
                    town=town,
                    center_lat=lat,
                    center_lng=lng,
                    limit=SCRAPE_LIMIT,
                )
                if records:
                    cache_file.write_text(
                        json.dumps(records, indent=2, ensure_ascii=False),
                        encoding="utf-8",
                    )
                else:
                    cache_file.unlink(missing_ok=True)
            else:
                records = _scrape_single_category(category, town, cache_file)

            raw_by_category[category] = records
            scraped_live = True
            _log(f"[INFO] '{category}': scraped {len(records)} records")
        except Exception as exc:
            raw_by_category[category] = []
            errors.append(f"Scraping failed for '{category}': {exc}")
            _log(f"[WARN] Scraping failed for '{category}': {exc}")

    return {**state, "raw_by_category": raw_by_category, "errors": errors}


def _cross_category_dedup_key(record: dict[str, Any]) -> str:
    maps_url = record.get("maps_url") or ""
    cid_match = re.search(r"!1s(0x[0-9a-fA-F]+:0x[0-9a-fA-F]+)", maps_url)
    if cid_match:
        return f"cid:{cid_match.group(1).lower()}"

    lat = record.get("latitude")
    lng = record.get("longitude")
    norm_name = clean_business_name(record.get("business_name")).lower()
    return f"fallback:{lat}|{lng}|{norm_name}"


def clean_and_validate(state: AgentState) -> AgentState:
    _log("[INFO] Node: clean_and_validate")
    town = state["town"]
    categories = state["categories"]
    raw_by_category = state.get("raw_by_category", {})
    errors = list(state.get("errors", []))

    try:
        center_coords = geocode_location(town)
    except Exception as exc:
        center_coords = (None, None)
        errors.append(f"Geocoding error for '{town}': {exc}")

    if center_coords[0] is None or center_coords[1] is None:
        errors.append(
            f"Geocoding failed for '{town}'; radius filtering skipped for this run."
        )

    per_category_capped: list[dict[str, Any]] = []
    per_category_stats: dict[str, Any] = {}

    for category in categories:
        raw_records = raw_by_category.get(category, [])
        cleaned_cat, cat_stats = clean_and_filter(
            raw_records=raw_records,
            location=town,
            radius_km=RADIUS_KM,
            center_coords=center_coords,
        )
        capped = cleaned_cat[:KEEP_PER_CATEGORY]
        cat_stats["kept_after_cap"] = len(capped)
        per_category_stats[category] = cat_stats
        per_category_capped.extend(capped)
        _log(f"[INFO] '{category}': kept {len(capped)} of {len(raw_records)} raw")

    seen_keys: set[str] = set()
    final_cleaned: list[dict[str, Any]] = []
    cross_cat_removed = 0

    for rec in per_category_capped:
        key = _cross_category_dedup_key(rec)
        if key in seen_keys:
            cross_cat_removed += 1
            continue
        seen_keys.add(key)
        final_cleaned.append(rec)

    per_category_stats["_cross_category"] = {
        "removed": cross_cat_removed,
        "kept": len(final_cleaned),
    }
    _log(
        f"[INFO] Cross-category deduplication: removed {cross_cat_removed} duplicates, "
        f"kept {len(final_cleaned)} unique records"
    )

    return {
        **state,
        "cleaned": final_cleaned,
        "stats": per_category_stats,
        "errors": errors,
    }


def get_category_stats(stats: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return category entries from stats while excluding internal '_' metadata keys."""
    return {
        key: value
        for key, value in stats.items()
        if not key.startswith("_") and isinstance(value, dict)
    }


def build_agent():
    workflow = StateGraph(AgentState)
    workflow.add_node("resolve_location", resolve_location)
    workflow.add_node("scrape_businesses", scrape_businesses)
    workflow.add_node("clean_and_validate", clean_and_validate)

    workflow.set_entry_point("resolve_location")
    workflow.add_edge("resolve_location", "scrape_businesses")
    workflow.add_edge("scrape_businesses", "clean_and_validate")
    workflow.add_edge("clean_and_validate", END)

    return workflow.compile()


def run_agent(user_request: str, use_cache: bool = True) -> dict[str, Any]:
    agent = build_agent()
    initial_state: AgentState = {
        "user_request": user_request,
        "town": "",
        "categories": [],
        "raw_by_category": {},
        "cleaned": [],
        "stats": {},
        "errors": [],
    }
    config: RunnableConfig = {"configurable": {"use_cache": use_cache}}
    return agent.invoke(initial_state, config=config)