import argparse
import json
import random
import re
import time
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError


def extract_coordinates(url: str) -> tuple[float | None, float | None]:
    """Extract exact business pin coordinates from a Google Maps URL."""
    pin_match = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", url)
    if pin_match:
        return float(pin_match.group(1)), float(pin_match.group(2))

    view_match = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", url)
    if view_match:
        return float(view_match.group(1)), float(view_match.group(2))

    return None, None


def dismiss_consent(page) -> None:
    """Click through Google consent screen if it appears."""
    for label in ("Accept all", "Reject all", "I agree"):
        try:
            btn = page.get_by_role("button", name=label)
            if btn.is_visible(timeout=2000):
                btn.click()
                time.sleep(1.5)
                return
        except Exception:
            continue


def extract_rating(page) -> float | None:
    """Extract rating with fallback if Google changes class names."""
    try:
        rating_el = page.locator('div.F7nice span[aria-hidden="true"]').first
        if rating_el.count():
            raw = rating_el.inner_text().strip().replace(",", ".")
            return float(raw)
    except Exception:
        pass

    try:
        star_el = page.locator('span[role="img"][aria-label*="stars"]').first
        if star_el.count():
            label = star_el.get_attribute("aria-label") or ""
            match = re.search(r"(\d+(?:\.\d+)?)", label)
            if match:
                return float(match.group(1))
    except Exception:
        pass

    return None


def extract_google_category(page) -> str | None:
    """Extract Google's own category text from the place detail page."""
    for selector in ('button[jsaction*="category"]', "button.DkEaL"):
        try:
            el = page.locator(selector).first
            if el.count():
                text = el.inner_text().strip()
                if text:
                    return text
        except Exception:
            continue
    return None


def scrape_google_maps(
    category: str,
    location: str,
    max_results: int = 10,
    headed: bool = False,
) -> list[dict]:
    query = f"{category} in {location}"
    search_url = f"https://www.google.com/maps/search/{query.replace(' ', '+')}"
    results: list[dict] = []

    print(f"[INFO] Searching: {query}", flush=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not headed)
        context = browser.new_context(
            locale="en-IN",
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()
        page.goto(search_url, timeout=60000, wait_until="domcontentloaded")
        dismiss_consent(page)

        listing_urls: list[str] = []
        single_place = False

        try:
            page.wait_for_selector('div[role="feed"]', timeout=15000)
        except PlaywrightTimeoutError:
            if "/maps/place/" in page.url:
                print("[INFO] Redirected to a single place page. Extracting details...", flush=True)
                listing_urls = [page.url]
                single_place = True
            else:
                print("[WARN] Results feed did not load (CAPTCHA, no results, or UI change).", flush=True)
                browser.close()
                return results

        if not single_place:
            feed = page.locator('div[role="feed"]')
            seen_urls: set[str] = set()
            stale_scrolls = 0

            while len(listing_urls) < max_results and stale_scrolls < 4:
                prev_count = len(listing_urls)
                links = page.locator('a[href*="/maps/place/"]').all()

                for link in links:
                    href = link.get_attribute("href")
                    if href and href not in seen_urls:
                        seen_urls.add(href)
                        listing_urls.append(href)
                        if len(listing_urls) >= max_results:
                            break

                if len(listing_urls) >= max_results:
                    break

                if page.locator("text=reached the end of the list").is_visible():
                    break

                feed.evaluate("el => el.scrollBy(0, 1200)")
                time.sleep(random.uniform(1.5, 2.8))

                if len(listing_urls) == prev_count:
                    stale_scrolls += 1
                else:
                    stale_scrolls = 0

            print(f"[INFO] Collected {len(listing_urls)} place links. Extracting details...", flush=True)

        for idx, place_url in enumerate(listing_urls, start=1):
            try:
                if not single_place:
                    page.goto(place_url, timeout=30000, wait_until="domcontentloaded")
                page.wait_for_selector("h1", timeout=10000)
                time.sleep(random.uniform(1.2, 2.4))

                # Business name
                name_el = page.locator("h1.DUwDvf").first
                if not name_el.count():
                    name_el = page.locator("h1").last
                name = name_el.inner_text().strip()

                # Google's own category
                google_category = extract_google_category(page)

                # Address
                addr_el = page.locator('button[data-item-id="address"]').first
                address = (
                    (addr_el.get_attribute("aria-label") or "").replace("Address:", "").strip() or None
                    if addr_el.count()
                    else None
                )

                # Phone
                phone_el = page.locator('button[data-item-id^="phone:"]').first
                phone = (
                    (phone_el.get_attribute("aria-label") or "").replace("Phone:", "").strip() or None
                    if phone_el.count()
                    else None
                )

                # Website
                web_el = page.locator('a[data-item-id="authority"]').first
                website = (
                    web_el.get_attribute("href") or None
                    if web_el.count()
                    else None
                )

                rating = extract_rating(page)
                lat, lng = extract_coordinates(place_url)
                if lat is None or lng is None:
                    lat, lng = extract_coordinates(page.url)

                record = {
                    "business_name": name,
                    "category": category,
                    "google_category": google_category,
                    "rating": rating,
                    "address": address,
                    "phone": phone,
                    "website": website,
                    "latitude": lat,
                    "longitude": lng,
                    "maps_url": page.url,
                }
                results.append(record)
                print(f"[{idx}/{len(listing_urls)}] {name} | Rating: {rating} | Phone: {phone}", flush=True)

            except Exception as exc:
                print(f"[{idx}/{len(listing_urls)}] Skipped due to error: {exc}", flush=True)

        browser.close()

    return results


def main():
    parser = argparse.ArgumentParser(description="Standalone Google Maps Scraper")
    parser.add_argument("--category", required=True, help="Business category (e.g., Gyms)")
    parser.add_argument("--location", required=True, help="Target town/city (e.g., Thanjavur, Tamil Nadu)")
    parser.add_argument("--max-results", type=int, default=10, help="Max listings to scrape")
    parser.add_argument("--output", default="cache/test_output.json", help="Output JSON file path")
    parser.add_argument("--headed", action="store_true", help="Show browser window while scraping")
    args = parser.parse_args()

    data = scrape_google_maps(
        category=args.category,
        location=args.location,
        max_results=args.max_results,
        headed=args.headed,
    )

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[DONE] Saved {len(data)} records to {output_path}", flush=True)


if __name__ == "__main__":
    main()