import argparse
from pathlib import Path

from agent import DEFAULT_CATEGORIES, DEFAULT_TOWN, run_agent
from export import save_outputs

BASE_DIR = Path(__file__).resolve().parent


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the Location-Based Business Data Scraper Agent"
    )
    parser.add_argument(
        "--request",
        default="",
        help='Optional natural-language request (e.g., "gyms and jewellers in Thanjavur")',
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="When no --request is given, scrape all DEFAULT_CATEGORIES instead of QUICK_DEFAULTS",
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Ignore cached raw scrapes and fetch fresh data",
    )
    parser.add_argument(
        "--out-dir",
        default=str(BASE_DIR / "outputs"),
        help="Directory to write CSV, JSON, and XLSX files",
    )
    args = parser.parse_args()

    request_text = args.request.strip()
    if not request_text and args.all:
        request_text = f"{', '.join(DEFAULT_CATEGORIES)} in {DEFAULT_TOWN}"

    result = run_agent(user_request=request_text, use_cache=not args.refresh)
    paths = save_outputs(result["cleaned"], out_dir=args.out_dir)

    stats = result.get("stats", {})
    cross_cat = stats.get("_cross_category", {})
    cross_cat_removed = int(cross_cat.get("removed", 0) or 0)

    print(f"\nTown: {result['town']}")
    print("Per-category counts:")
    for category, cat_stats in stats.items():
        if category.startswith("_"):
            continue
        print(
            f"  - {category}: raw={cat_stats.get('total_raw', 0)}, "
            f"cleaned={cat_stats.get('kept', 0)}, "
            f"saved={cat_stats.get('kept_after_cap', 0)}"
        )

    print(f"Cross-category duplicates removed: {cross_cat_removed}")
    print(f"\nTotal saved: {len(result['cleaned'])}")

    if result["errors"]:
        print("\nNotes / Errors:")
        for err in result["errors"]:
            print(f"  - {err}")

    print("\nOutput files:")
    for fmt, path in paths.items():
        print(f"  - {fmt.upper()}: {path}")


if __name__ == "__main__":
    main()