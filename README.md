# Location-Based Business Data Scraper Agent

An AI agent that finds local businesses in a town across many categories (gyms, jewellery shops, restaurants, hospitals and more), cleans and validates the data, and exports it to **CSV, JSON and Excel**. It comes with a CLI and a Streamlit web UI.

**Live demo:** https://business-scraper-agent-npu5xqqglaq396hqhuh9ip.streamlit.app/

> The hosted demo serves **cached data** (Thanjavur, all 18 categories, plus two Kumbakonam categories). Live scraping needs a local browser, so it runs on your own machine (see [Setup](#setup)).

> Demo town: **Thanjavur, Tamil Nadu**. The tool is not hardcoded to it. Any town works when run locally (also tested on **Kumbakonam**).

![alt text](<docs/Screenshot 2026-12-01 123636.jpg>)
![alt text](<docs/Screenshot 2026-12-01 123731.jpg>)
![alt text](<docs/Screenshot 2026-12-01 123810.jpg>)
---

## Features

- **Natural-language requests.** Type "gyms and jewellers in Kumbakonam" and the agent works out the town and the categories.
- **18 built-in categories.** Gyms, Jewellery shops, Restaurants, Hospitals, Pharmacies, Hotels, Banks, Furniture stores, Supermarkets, Clothing stores, Electronics shops, Bakeries, Cafes, Salons, Schools, Petrol pumps, Mobile shops, Bookstores. Custom categories also work.
- **Required fields.** Business Name, Category, Address, Phone, Website, Rating. Also Google Category and Distance (km) from the town centre.
- **Location-bleed filter.** Google Maps pads small-town searches with results from neighbouring towns. Each business is checked by coordinates against a radius around the town centre (default 8 km), and anything outside is dropped.
- **Data cleaning.**
  - Duplicates removed by Google place ID, within a category and across categories (the same cafe listed under Restaurants and Cafes is kept once).
  - Phone numbers are standardised to `+91 xxxxx xxxxx` format.
  - Website tracking parameters (`utm_*`) are stripped.
  - Missing values stay blank. There are no fake "N/A" strings.
- **Caching.** Scraped results are stored per town and category, so repeat runs finish in seconds. `--refresh` forces a live scrape.
- **Resilient by design.** If one category fails, the others continue. If the LLM is unreachable, a keyword fallback still understands the request.
- **Streamlit UI ("Night Atlas" map theme).** Interactive colour-coded map, table and card views, category filter and search, KPI cards, an insights tab, and CSV/JSON/Excel downloads.
- **Excel export.** Styled header, frozen header row, auto column width, sorted by Category and then Rating, phone numbers stored as text.

---

## How it works

The agent is a fixed three-node **LangGraph** pipeline. The LLM is used in exactly one place.

```
User request ──▶ [1] resolve_location ──▶ [2] scrape_businesses ──▶ [3] clean_and_validate ──▶ CSV / JSON / XLSX
                     (LLM)                  (Playwright)              (pure Python)
```

| Node | What it does |
|---|---|
| `resolve_location` | An LLM (Groq, structured output with Pydantic) turns free text into `{town, categories}`. It never adds categories the user did not ask for. If the call fails, a keyword matcher takes over. An empty request uses the defaults. |
| `scrape_businesses` | For each category, runs the Playwright scraper as a subprocess against Google Maps (`"{category} in {town}"`). Scrolls the results feed, collects up to 15 listings, opens each one and extracts the details. Uses the cache when available. |
| `clean_and_validate` | Geocodes the town centre, then for each category applies the dedupe, radius filter and phone/website cleanup, keeps the first 10 per category in Google's relevance order, and finally dedupes across categories. |

---

## Design decisions

**Scraping Google Maps with Playwright instead of a paid API.** The Google Places API needs a billing account, and the SerpAPI free tier is small. Playwright needs no paid key. The trade-off is that selectors can break when Google changes its page, and scraping Google Maps is against Google's terms (see Limitations).

**The LLM only does what needs language understanding.** Parsing "gyms and jewellers in Kumbakonam" is a language task, so the LLM handles it. Deduplication, phone formatting and the location filter are deterministic, so they are plain Python. An 8B-class model on hundreds of records could silently drop rows or alter phone digits.

**Coordinates, not string matching, for the location filter.** Matching "Thanjavur" in an address fails for plus-code addresses (for example `Q474+29R, ...`). Every Google Maps place link contains the business's exact latitude and longitude, so the filter uses haversine distance from the geocoded town centre.

**The scraper runs as a subprocess.** Playwright's sync API breaks inside Streamlit on Windows (asyncio event-loop errors). Running `scraper.py` as a separate process avoids this, lets us kill a hung scrape after 300 seconds, and keeps the UI from ever importing Playwright.

**Scrape 15, keep 10.** Cleaning can drop records (radius, duplicates). Scraping a few extra means each category still ends with 10. Both numbers are constants at the top of `agent.py`.

**Caching everything expensive.** Scraped data is cached per town and category. Town geocoding (OpenStreetMap Nominatim) is cached too, so the free service is not called on every run.

**Model choice.** The Groq model is read from the `GROQ_MODEL` environment variable, so it can be swapped without code changes. The original choice (`llama-3.1-8b-instant`) was not available on the account used for development, so the project uses `openai/gpt-oss-20b`.

---

## Tech stack

| Area | Tools |
|---|---|
| Language | Python 3.10+ (developed on 3.12, Windows) |
| Agent framework | LangGraph (`StateGraph`) |
| LLM | Groq via `langchain-groq`, structured output validated with Pydantic |
| Scraping | Playwright (headless Chromium) |
| Geocoding | OpenStreetMap Nominatim (`requests`) |
| Data and export | pandas, openpyxl |
| Interface | Streamlit, pydeck (map), CLI |

---

## Project structure

```
business_scraper_agent/
├── agent.py            # LangGraph pipeline: resolve_location, scrape_businesses, clean_and_validate
├── scraper.py          # Playwright Google Maps scraper (standalone CLI, run as a subprocess by the agent)
├── cleaner.py          # Geocoding, haversine radius filter, dedupe, phone/website cleanup
├── export.py           # CSV, JSON and styled XLSX writers
├── schemas.py          # Pydantic models
├── run_agent_cli.py    # Command-line entry point
├── app.py              # Streamlit UI
├── .streamlit/
│   └── config.toml     # UI theme
├── cache/              # Cached raw scrapes and the geocode cache
├── outputs/            # Generated CSV, JSON and XLSX
├── sample_data/        # Sample data for demos
├── requirements.txt
├── .env.example
└── README.md
```

---

## Hosted demo vs local run

| | Hosted demo (Streamlit Cloud) | Local run |
|---|---|---|
| Data | Cached scrapes committed in `cache/` | Cached or live |
| Towns | Thanjavur (18 categories), Kumbakonam (Gyms, Jewellery shops) | Any town |
| Live scraping | Not available (no browser on the host, and Google tends to block cloud IPs) | Yes, about 1 minute per category |
| Natural-language parsing | Works if a Groq key is set in the app's Secrets; otherwise the keyword fallback is used | Works with `GROQ_API_KEY` in `.env` |

On the hosted app, keep **Use cached scrapes** ticked. A town or category that is not cached shows a "scrape failed" warning instead of results.

---

## Setup

```bash
# 1. Create and activate a virtual environment
python -m venv venv
venv\Scripts\activate          # Windows
# source venv/bin/activate     # macOS / Linux

# 2. Install dependencies
pip install -r requirements.txt

# 3. Install the browser used by Playwright
playwright install chromium

# 4. Add your key
cp .env.example .env           # Windows: copy .env.example .env
```

Edit `.env`:

```
GROQ_API_KEY=your_key_here
GROQ_MODEL=openai/gpt-oss-20b
```

Get a free key at [console.groq.com](https://console.groq.com). Never commit `.env`. It is listed in `.gitignore`.

**Deploying to Streamlit Cloud:** there is no `.env` there. Add the same two values under **App settings → Secrets**:

```toml
GROQ_API_KEY = "your_key_here"
GROQ_MODEL = "openai/gpt-oss-20b"
```

Choose Python 3.12 in Advanced settings and keep the `cache/` folder committed, because the hosted app reads it.

---

## Usage

### Web UI

```bash
streamlit run app.py
```

1. Type a request, or set the town and pick categories in the sidebar. Tick **Select all categories** for all 18.
2. Leave **Use cached scrapes** ticked for instant results. Untick it to scrape live (about 1 minute per new category).
3. Click **Run Agent**.
4. Explore the map, the table or cards, and the insights tab, then download CSV, JSON or Excel.

### Command line

```bash
# Natural-language request
python run_agent_cli.py --request "gyms and jewellers in Thanjavur"

# The 5 quick-default categories in the default town
python run_agent_cli.py

# All 18 categories
python run_agent_cli.py --all

# Ignore the cache and scrape live
python run_agent_cli.py --request "bakeries in Kumbakonam" --refresh
```

Output files are written to `outputs/businesses.csv`, `outputs/businesses.json` and `outputs/businesses.xlsx`.

### Scraper on its own

```bash
python scraper.py --category "Gyms" --location "Thanjavur, Tamil Nadu" --max-results 15 --headed
```

`--headed` opens a visible browser window, which helps when debugging selectors.

---

## Output format

| Column | Notes |
|---|---|
| Business Name | As listed on Google Maps |
| Category | The category searched |
| Address | Full address; some use a Google plus code for the street part |
| Phone | Normalised to `+91 ...` where applicable; blank if not listed |
| Website | Tracking parameters removed; blank if not listed |
| Rating | Google rating; blank if the business has none |
| Google Category | Google's own label (for example "Jewelry store") |
| Distance (km) | Distance from the town centre |

---

## Results

- **Thanjavur:** all 18 categories, 10 businesses per category, 178 unique businesses after cross-category deduplication (2 duplicates removed).
- **Kumbakonam:** tested end to end from a natural-language request, with live scraping, geocoding and radius filtering.

---

## Limitations

- **Terms of service.** Scraping Google Maps goes against Google's terms of service. This project is meant for local, educational use. Do not deploy it publicly or resell the data. For production, use the Google Places API.
- **Fragile selectors.** Google can change its page structure and break the scraper. Expect to maintain it, and expect occasional CAPTCHAs or blocks on long runs. Use the cache for demos.
- **Top results, not best-rated.** Each category keeps the first 10 results in Google's relevance order. They are not the 10 highest-rated businesses, and the order can change between live runs.
- **Blank fields are normal.** Some businesses have no phone, website or rating on Google, and the cell stays empty.
- **Chains list central numbers.** Banks, petrol pumps and some pharmacies show a toll-free or head-office number, not a local one. The data is shown as Google lists it.
- **Search by town name.** Input is a town or city name, which is geocoded. There is no live GPS button. Browser geolocation was left out to avoid a fragile dependency.
- **Some listings are near-duplicates.** Chains can have several branches (different place IDs) with the same phone number. Both are kept.
- **Live scraping is slow.** About 1 minute per category, so a full 18-category live run takes close to 20 minutes.
- **The hosted demo cannot scrape.** Streamlit Cloud has no Chromium, and Google tends to block cloud IP ranges. The hosted app serves cached data only, so run the project locally for new towns.
- **Nominatim usage limits.** Geocoding uses the free OpenStreetMap service, so keep requests light. The result is cached.

---

## Possible improvements

- Add a review-count field so ratings can be weighted.
- Add a Google Places API data source behind the same interface.
- Allow coordinates as direct input.
- Let the user click a map pin to highlight its row.
- Add unit tests for the cleaning functions (phone formats, haversine, dedupe).