import os
from typing import Any

import requests

SERPAPI_SEARCH_URL = "https://serpapi.com/search.json"
REQUEST_TIMEOUT = 30
MAX_REQUESTS_PER_CATEGORY = 2


def _normalize_place(item: dict[str, Any], category: str) -> dict[str, Any]:
    """Map a SerpAPI Google Maps local_results item to the Playwright scraper schema."""
    gps = item.get("gps_coordinates") or {}
    latitude = gps.get("latitude")
    longitude = gps.get("longitude")

    place_id = item.get("place_id") or None
    maps_url = (
        f"https://www.google.com/maps/place/?q=place_id:{place_id}"
        if place_id
        else None
    )

    business_name = item.get("title") or None
    google_category = item.get("type") or None
    rating = item.get("rating")
    address = item.get("address") or None
    phone = item.get("phone") or None
    website = item.get("website") or None

    return {
        "business_name": business_name,
        "category": category,
        "google_category": google_category,
        "rating": rating if rating is not None else None,
        "address": address,
        "phone": phone,
        "website": website,
        "latitude": latitude if latitude is not None else None,
        "longitude": longitude if longitude is not None else None,
        "maps_url": maps_url,
        "place_id": place_id,
    }


def search_category(
    category: str,
    town: str,
    center_lat: float,
    center_lng: float,
    limit: int = 15,
) -> list[dict[str, Any]]:
    """Fetch business listings for a category via SerpAPI Google Maps engine."""
    api_key = os.getenv("SERPAPI_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "SERPAPI_KEY is not set in the environment. "
            "Set SERPAPI_KEY to use the 'api' scraping backend."
        )

    collected: list[dict[str, Any]] = []
    start = 0

    for page_num in range(MAX_REQUESTS_PER_CATEGORY):
        params: dict[str, Any] = {
            "engine": "google_maps",
            "type": "search",
            "q": f"{category} in {town}",
            "ll": f"@{center_lat},{center_lng},13z",
            "hl": "en",
            "gl": "in",
            "api_key": api_key,
        }
        if start > 0:
            params["start"] = start

        try:
            response = requests.get(
                SERPAPI_SEARCH_URL,
                params=params,
                timeout=REQUEST_TIMEOUT,
            )
            response.raise_for_status()
        except requests.Timeout as exc:
            raise RuntimeError(
                f"SerpAPI request timed out after {REQUEST_TIMEOUT}s "
                f"for category '{category}' in '{town}'."
            ) from exc
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "unknown"
            raise RuntimeError(
                f"SerpAPI HTTP error (status {status}) "
                f"for category '{category}' in '{town}'."
            ) from exc
        except requests.RequestException as exc:
            raise RuntimeError(
                f"SerpAPI network error for category '{category}' in '{town}': "
                f"{exc.__class__.__name__}"
            ) from exc

        try:
            payload = response.json()
        except ValueError as exc:
            raise RuntimeError(
                f"SerpAPI returned invalid JSON for category '{category}' in '{town}'."
            ) from exc

        if isinstance(payload, dict) and payload.get("error"):
            raise RuntimeError(
                f"SerpAPI error for '{category}' in '{town}': {payload['error']}"
            )

        local_results = payload.get("local_results") or []
        if not isinstance(local_results, list):
            local_results = []

        for item in local_results:
            if isinstance(item, dict):
                collected.append(_normalize_place(item, category=category))
                if len(collected) >= limit:
                    break

        if len(collected) >= limit:
            break

        pagination = payload.get("serpapi_pagination") or {}
        has_next = isinstance(pagination, dict) and bool(pagination.get("next"))
        if not has_next or page_num + 1 >= MAX_REQUESTS_PER_CATEGORY:
            break

        start = 20

    if not collected:
        raise RuntimeError(
            f"SerpAPI returned empty results for '{category}' in '{town}'."
        )

    return collected[:limit]