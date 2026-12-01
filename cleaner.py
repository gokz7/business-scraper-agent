import argparse
import json
import math
import re
import unicodedata
from pathlib import Path
from typing import Any

import requests

from schemas import BusinessRecord

BASE_DIR = Path(__file__).resolve().parent
GEOCODE_CACHE_FILE = BASE_DIR / "cache" / "geocode.json"


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometres between two coordinates."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2) ** 2
    )
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _load_geocode_cache() -> dict[str, Any]:
    if GEOCODE_CACHE_FILE.exists():
        try:
            return json.loads(GEOCODE_CACHE_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _save_geocode_cache(cache: dict[str, Any]) -> None:
    GEOCODE_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    GEOCODE_CACHE_FILE.write_text(
        json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _pick_best_nominatim_result(results: list[dict[str, Any]]) -> dict[str, Any]:
    """Prefer town/city/suburb settlements over district or taluk boundaries."""
    settlement_types = {
        "city",
        "town",
        "village",
        "suburb",
        "neighbourhood",
        "hamlet",
        "municipality",
    }
    admin_boundaries = {"state_district", "county", "state", "region", "country"}

    for item in results:
        if item.get("class") == "place" and item.get("type") in settlement_types:
            return item

    for item in results:
        if item.get("addresstype") in settlement_types:
            return item

    for item in results:
        if item.get("class") == "place":
            return item

    for item in results:
        if item.get("addresstype") not in admin_boundaries:
            return item

    return results[0]


def geocode_location(location: str) -> tuple[float | None, float | None]:
    """Resolve a town/city name or 'lat, lng' string into (latitude, longitude) with disk caching."""
    coord_match = re.match(
        r"^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$", location
    )
    if coord_match:
        return float(coord_match.group(1)), float(coord_match.group(2))

    cache_key = re.sub(r"\s+", " ", location.strip().lower())
    cache = _load_geocode_cache()
    if cache_key in cache:
        entry = cache[cache_key]
        print(
            f"[INFO] Geocode cache HIT for '{location}' -> ({entry['lat']}, {entry['lng']})"
        )
        return float(entry["lat"]), float(entry["lng"])

    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": location, "format": "json", "limit": 10},
            headers={"User-Agent": "LocalBusinessScraperAgent/1.0"},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        if data:
            best = _pick_best_nominatim_result(data)
            lat, lng = float(best["lat"]), float(best["lon"])
            cache[cache_key] = {
                "lat": lat,
                "lng": lng,
                "display_name": best.get("display_name"),
            }
            _save_geocode_cache(cache)
            print(
                f"[INFO] Geocoded '{location}' -> {best.get('display_name')} "
                f"(class={best.get('class')}, type={best.get('type')}, addresstype={best.get('addresstype')})"
            )
            return lat, lng
    except Exception as exc:
        print(f"[WARN] Geocoding failed for '{location}': {exc}")

    return None, None


def clean_business_name(name: str | None) -> str:
    """Normalize Unicode with NFKC and collapse extra whitespace."""
    if not name:
        return ""
    normalized = unicodedata.normalize("NFKC", name.replace("\u00a0", " "))
    return re.sub(r"\s+", " ", normalized).strip()


def standardize_phone(phone: str | None) -> str | None:
    """Replace non-breaking spaces and convert leading '0' to '+91 ' while keeping Google's spacing."""
    if not phone:
        return None

    cleaned = phone.replace("\u00a0", " ").strip()
    if not cleaned:
        return None

    if cleaned.startswith("+91"):
        return cleaned

    if cleaned.startswith("0"):
        return f"+91 {cleaned[1:].lstrip()}"

    return cleaned


def clean_website(website: str | None) -> str | None:
    """Strip query strings (e.g. UTM tracking parameters) from a website URL."""
    if not website:
        return None
    cleaned = website.split("?", 1)[0].strip()
    return cleaned or None


def clean_address(address: str | None) -> str | None:
    """Normalize whitespace while preserving Plus Codes and street details."""
    if not address:
        return None
    return re.sub(r"\s+", " ", address.replace("\u00a0", " ")).strip() or None


def extract_place_id(maps_url: str | None) -> str | None:
    """Extract Google's unique Place ID or hex CID from a Maps URL for deduplication."""
    if not maps_url:
        return None
    place_match = re.search(r"!19s([^?&!]+)", maps_url)
    if place_match:
        return place_match.group(1)
    cid_match = re.search(r"!1s(0x[0-9a-fA-F]+:0x[0-9a-fA-F]+)", maps_url)
    if cid_match:
        return cid_match.group(1)
    return None


def clean_and_filter(
    raw_records: list[dict[str, Any]],
    location: str,
    radius_km: float = 8.0,
    center_coords: tuple[float | None, float | None] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Deduplicate, standardize, and filter records strictly by coordinate radius."""
    if center_coords is None:
        center_lat, center_lng = geocode_location(location)
    else:
        center_lat, center_lng = center_coords

    seen_keys: set[str] = set()
    cleaned_records: list[dict[str, Any]] = []

    stats: dict[str, Any] = {
        "total_raw": len(raw_records),
        "duplicates_removed": 0,
        "out_of_radius_removed": 0,
        "missing_coords_kept": 0,
        "kept": 0,
        "center_lat": center_lat,
        "center_lng": center_lng,
    }

    for rec in raw_records:
        name = clean_business_name(rec.get("business_name"))
        if not name:
            continue

        phone = standardize_phone(rec.get("phone"))
        address = clean_address(rec.get("address"))
        website = clean_website(rec.get("website"))
        maps_url = rec.get("maps_url")

        # 1. Deduplicate by Place ID first, else normalized name + phone
        place_id = extract_place_id(maps_url)
        dedup_key = place_id or f"{name.lower()}|{phone or ''}"
        if dedup_key in seen_keys:
            stats["duplicates_removed"] += 1
            continue
        seen_keys.add(dedup_key)

        # 2. Strict coordinate-based radius filter
        lat = rec.get("latitude")
        lng = rec.get("longitude")
        distance_km = None

        if (
            center_lat is not None
            and center_lng is not None
            and lat is not None
            and lng is not None
        ):
            distance_km = round(haversine_km(center_lat, center_lng, lat, lng), 2)
            if distance_km > radius_km:
                stats["out_of_radius_removed"] += 1
                continue
        else:
            stats["missing_coords_kept"] += 1

        # 3. Validate via Pydantic
        validated = BusinessRecord(
            business_name=name,
            category=(rec.get("category") or "Uncategorized").strip(),
            google_category=rec.get("google_category"),
            rating=rec.get("rating"),
            address=address,
            phone=phone,
            website=website,
            latitude=lat,
            longitude=lng,
            distance_km=distance_km,
            maps_url=maps_url,
        )
        cleaned_records.append(validated.model_dump())

    stats["kept"] = len(cleaned_records)
    return cleaned_records, stats


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Test cleaner.py on a raw scraped JSON file"
    )
    parser.add_argument("--input", default="cache/test_output.json")
    parser.add_argument("--location", default="Thanjavur, Tamil Nadu")
    parser.add_argument("--radius", type=float, default=8.0)
    args = parser.parse_args()

    raw = json.loads(Path(args.input).read_text(encoding="utf-8"))
    cleaned, stats = clean_and_filter(raw, location=args.location, radius_km=args.radius)

    print("Stats:", json.dumps(stats, indent=2))
    print("\nFirst 2 cleaned records:")
    print(json.dumps(cleaned[:2], indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()