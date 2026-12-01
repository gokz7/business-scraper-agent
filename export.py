import io
import json
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

EXCEL_COLUMNS: list[tuple[str, str]] = [
    ("Business Name", "business_name"),
    ("Category", "category"),
    ("Address", "address"),
    ("Phone", "phone"),
    ("Website", "website"),
    ("Rating", "rating"),
    ("Google Category", "google_category"),
    ("Distance (km)", "distance_km"),
]


def _sort_businesses(businesses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort by Category ascending, then Rating descending (missing ratings last)."""
    return sorted(
        businesses,
        key=lambda b: (
            (b.get("category") or "").lower(),
            b.get("rating") is None,
            -(float(b["rating"]) if b.get("rating") is not None else 0.0),
        ),
    )


def _format_cell_value(value: Any, field_key: str) -> Any:
    if value is None:
        return ""
    if field_key == "phone":
        return str(value)
    return value


def _build_workbook(businesses: list[dict[str, Any]]) -> Workbook:
    sorted_rows = _sort_businesses(businesses)

    wb = Workbook()
    ws = wb.active
    ws.title = "Businesses"
    ws.freeze_panes = "A2"

    header_fill = PatternFill(
        start_color="1F4E78", end_color="1F4E78", fill_type="solid"
    )
    header_font = Font(bold=True, color="FFFFFF")
    header_align = Alignment(horizontal="left", vertical="center")

    headers = [label for label, _ in EXCEL_COLUMNS]
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_align

    phone_col_idx = headers.index("Phone") + 1

    for row_idx, rec in enumerate(sorted_rows, start=2):
        row_values = [
            _format_cell_value(rec.get(key), key) for _, key in EXCEL_COLUMNS
        ]
        ws.append(row_values)

        phone_cell = ws.cell(row=row_idx, column=phone_col_idx)
        phone_cell.number_format = "@"

    for col_idx, header in enumerate(headers, start=1):
        max_len = len(header)
        for row_idx in range(2, ws.max_row + 1):
            val = ws.cell(row=row_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 4, 55)

    return wb


def to_excel_bytes(businesses: list[dict[str, Any]]) -> bytes:
    """Return styled XLSX file content as bytes for Streamlit downloads."""
    wb = _build_workbook(businesses)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def save_outputs(
    businesses: list[dict[str, Any]], out_dir: str | Path
) -> dict[str, Path]:
    """Write sorted businesses to CSV, JSON, and styled XLSX inside out_dir."""
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    sorted_rows = _sort_businesses(businesses)

    # 1. JSON
    json_path = out_path / "businesses.json"
    json_path.write_text(
        json.dumps(sorted_rows, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    # 2. CSV (matching Excel column order, empty strings for missing values)
    csv_rows = [
        {
            label: _format_cell_value(rec.get(key), key)
            for label, key in EXCEL_COLUMNS
        }
        for rec in sorted_rows
    ]
    csv_path = out_path / "businesses.csv"
    df = pd.DataFrame(csv_rows, columns=[label for label, _ in EXCEL_COLUMNS])
    df.to_csv(csv_path, index=False, encoding="utf-8-sig")

    # 3. XLSX
    xlsx_path = out_path / "businesses.xlsx"
    xlsx_path.write_bytes(to_excel_bytes(sorted_rows))

    return {
        "csv": csv_path,
        "json": json_path,
        "xlsx": xlsx_path,
    }