"""File-structure detection for CSV/Excel imports (spec §6B).

Detects encoding, BOM, delimiter, quoting, line endings, header row, and
whether the file follows the Shopify product CSV layout.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from pathlib import Path

from charset_normalizer import from_bytes

SHOPIFY_SIGNATURE_COLUMNS = {"Handle", "Title", "Body (HTML)", "Vendor"}
SHOPIFY_KNOWN_COLUMNS = SHOPIFY_SIGNATURE_COLUMNS | {
    "Product Category", "Type", "Tags", "Published", "Option1 Name",
    "Option1 Value", "Option2 Name", "Option2 Value", "Option3 Name",
    "Option3 Value", "Variant SKU", "Variant Grams", "Variant Inventory Tracker",
    "Variant Inventory Qty", "Variant Inventory Policy", "Variant Fulfillment Service",
    "Variant Price", "Variant Compare At Price", "Variant Requires Shipping",
    "Variant Taxable", "Variant Barcode", "Image Src", "Image Position",
    "Image Alt Text", "Gift Card", "SEO Title", "SEO Description",
    "Variant Image", "Variant Weight Unit", "Variant Tax Code", "Cost per item",
    "Status",
}

HANDLE_COLUMN_HINTS = ("handle", "url key", "url_key", "slug", "url handle")
SKU_COLUMN_HINTS = ("variant sku", "sku", "item number", "article number", "mpn")

XLSX_MIME_TYPES = {
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
}


@dataclass
class SniffResult:
    encoding: str = "utf-8"
    has_bom: bool = False
    delimiter: str = ","
    quote_char: str = '"'
    line_ending: str = "\n"
    header_row_index: int = 0
    columns: list[str] = field(default_factory=list)
    is_shopify_format: bool = False
    handle_column: str | None = None
    sku_column: str | None = None
    is_excel: bool = False
    report: dict = field(default_factory=dict)


def _detect_encoding(sample: bytes) -> tuple[str, bool]:
    if sample.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig", True
    if sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16", True
    best = from_bytes(sample).best()
    if best is None:
        return "utf-8", False
    enc = best.encoding
    # Normalize ASCII to UTF-8: any UTF-8 writer round-trips identically
    if enc in ("ascii",):
        enc = "utf-8"
    return enc, False


def _detect_line_ending(sample: str) -> str:
    if "\r\n" in sample:
        return "\r\n"
    if "\r" in sample and "\n" not in sample:
        return "\r"
    return "\n"


def _find_header_row(rows: list[list[str]]) -> int:
    """First row where most cells are non-empty, short, and unique."""
    for i, row in enumerate(rows[:10]):
        cells = [c.strip() for c in row]
        non_empty = [c for c in cells if c]
        if len(non_empty) >= 2 and len(non_empty) >= len(cells) * 0.5:
            if len(set(c.lower() for c in non_empty)) == len(non_empty) and all(
                len(c) < 120 for c in non_empty
            ):
                return i
    return 0


def _pick_column(columns: list[str], hints: tuple[str, ...]) -> str | None:
    lowered = {c.lower().strip(): c for c in columns}
    for hint in hints:
        if hint in lowered:
            return lowered[hint]
    for hint in hints:
        for low, original in lowered.items():
            if hint in low:
                return original
    return None


def sniff_file(path: str | Path, mime_type: str = "") -> SniffResult:
    path = Path(path)
    if mime_type in XLSX_MIME_TYPES or path.suffix.lower() in (".xlsx", ".xls"):
        return _sniff_excel(path)

    raw = path.open("rb").read(1 << 20)  # 1 MB sample
    encoding, has_bom = _detect_encoding(raw)
    text = raw.decode(encoding, errors="replace")
    line_ending = _detect_line_ending(text)

    try:
        dialect = csv.Sniffer().sniff(text[:64_000], delimiters=",;\t|")
        delimiter, quote_char = dialect.delimiter, dialect.quotechar
    except csv.Error:
        # Fall back to counting candidates on the first line
        first = text.splitlines()[0] if text.splitlines() else ""
        delimiter = max(",;\t|", key=first.count) if first else ","
        quote_char = '"'

    reader = csv.reader(io.StringIO(text), delimiter=delimiter, quotechar=quote_char)
    head_rows = []
    for _ in range(12):
        try:
            head_rows.append(next(reader))
        except StopIteration:
            break
        except csv.Error:
            break
    header_idx = _find_header_row(head_rows)
    columns = [c.strip("﻿") for c in head_rows[header_idx]] if head_rows else []

    is_shopify = SHOPIFY_SIGNATURE_COLUMNS.issubset(set(columns))
    result = SniffResult(
        encoding=encoding,
        has_bom=has_bom,
        delimiter=delimiter,
        quote_char=quote_char,
        line_ending=line_ending,
        header_row_index=header_idx,
        columns=columns,
        is_shopify_format=is_shopify,
        handle_column="Handle" if is_shopify else _pick_column(columns, HANDLE_COLUMN_HINTS),
        sku_column="Variant SKU" if is_shopify else _pick_column(columns, SKU_COLUMN_HINTS),
    )
    unknown = [c for c in columns if is_shopify and c not in SHOPIFY_KNOWN_COLUMNS]
    result.report = {
        "sampled_bytes": len(raw),
        "column_count": len(columns),
        "custom_columns": unknown,  # preserved verbatim on export
    }
    return result


def _sniff_excel(path: Path) -> SniffResult:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    head_rows: list[list[str]] = []
    for i, row in enumerate(ws.iter_rows(max_row=12, values_only=True)):
        head_rows.append(["" if v is None else str(v) for v in row])
    wb.close()
    header_idx = _find_header_row(head_rows)
    columns = head_rows[header_idx] if head_rows else []
    columns = [c.strip() for c in columns]
    while columns and not columns[-1]:
        columns.pop()
    is_shopify = SHOPIFY_SIGNATURE_COLUMNS.issubset(set(columns))
    return SniffResult(
        encoding="binary",
        is_excel=True,
        header_row_index=header_idx,
        columns=columns,
        is_shopify_format=is_shopify,
        handle_column="Handle" if is_shopify else _pick_column(columns, HANDLE_COLUMN_HINTS),
        sku_column="Variant SKU" if is_shopify else _pick_column(columns, SKU_COLUMN_HINTS),
        report={"sheet": "active"},
    )
