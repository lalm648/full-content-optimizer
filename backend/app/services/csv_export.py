"""Shopify-compatible CSV export by raw-row replay (spec §18).

The exporter never rebuilds rows from the relational model. It streams the
byte-faithful `import_rows` in original order and overlays *approved* generated
values onto the exact cells they belong to. Everything else — blank columns,
custom columns, image-only rows, quoting-sensitive values, leading zeros —
passes through untouched.
"""
from __future__ import annotations

import csv
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.enums import FieldStatus
from app.models.generation import GeneratedField
from app.models.imports import ImportFile, ImportRow
from app.services.handles import MAX_HANDLE_LENGTH

# Internal field name -> Shopify CSV column (product-level fields live on the
# product's first row only; alt text lives on image rows).
FIELD_TO_COLUMN = {
    "title": "Title",
    "description": "Body (HTML)",
    "seo_title": "SEO Title",
    "meta_description": "SEO Description",
    "handle": "Handle",
    "tags": "Tags",
    "product_type": "Type",
    "category": "Product Category",
    "image_alt_text": "Image Alt Text",
}

SHOPIFY_REQUIRED_COLUMNS = ("Handle", "Title")
EXPORT_CHUNK = 2000


@dataclass
class ValidationReport:
    total_rows: int = 0
    total_products: int = 0
    total_variants: int = 0
    changed_cells: int = 0
    changed_fields: dict = field(default_factory=dict)
    unchanged_products: int = 0
    duplicate_handles: list = field(default_factory=list)
    duplicate_skus: list = field(default_factory=list)
    invalid_handles: list = field(default_factory=list)
    missing_required_columns: list = field(default_factory=list)
    duplicate_rows: int = 0
    warnings: list = field(default_factory=list)
    critical_errors: list = field(default_factory=list)

    @property
    def is_shopify_ready(self) -> bool:
        return not self.critical_errors

    def as_dict(self) -> dict:
        return {
            "total_rows": self.total_rows,
            "total_products": self.total_products,
            "total_variants": self.total_variants,
            "changed_cells": self.changed_cells,
            "changed_fields": self.changed_fields,
            "unchanged_products": self.unchanged_products,
            "duplicate_handles": self.duplicate_handles[:50],
            "duplicate_skus": self.duplicate_skus[:50],
            "invalid_handles": self.invalid_handles[:50],
            "missing_required_columns": self.missing_required_columns,
            "duplicate_rows": self.duplicate_rows,
            "warnings": self.warnings[:100],
            "critical_errors": self.critical_errors[:100],
            "is_shopify_ready": self.is_shopify_ready,
        }


def load_approved_overlays(
    db: Session,
    import_file_id: uuid.UUID,
    field_allowlist: list[str] | None = None,
) -> dict[uuid.UUID, dict[str, str]]:
    """product_id -> {internal field -> approved value}. Approved fields only —
    drafts, rejected, and pending values never reach an export."""
    approvable = (
        FieldStatus.APPROVED,
        FieldStatus.READY_FOR_SHOPIFY,
        FieldStatus.UPDATED_IN_SHOPIFY,
        FieldStatus.EXPORT_READY,
    )
    q = (
        select(GeneratedField)
        .join(ImportRow, ImportRow.product_id == GeneratedField.product_id)
        .where(
            ImportRow.import_file_id == import_file_id,
            GeneratedField.status.in_(approvable),
        )
        .distinct()
    )
    overlays: dict[uuid.UUID, dict[str, str]] = {}
    for gf in db.scalars(q):
        if field_allowlist and gf.field_name not in field_allowlist:
            continue
        if gf.field_name not in FIELD_TO_COLUMN:
            continue
        value = gf.edited_value if gf.edited_value is not None else gf.generated_value
        if value is None or value == "":
            continue  # never blank out an existing cell from an empty approval
        overlays.setdefault(gf.product_id, {})[gf.field_name] = value
    return overlays


def export_import_file(
    db: Session,
    import_file: ImportFile,
    output_path: str | Path,
    field_allowlist: list[str] | None = None,
) -> ValidationReport:
    report = ValidationReport()
    columns: list[str] = list(import_file.columns or [])
    if not columns:
        report.critical_errors.append("Import file has no recorded columns.")
        return report

    overlays = load_approved_overlays(db, import_file.id, field_allowlist)
    field_columns_present = {
        f: col for f, col in FIELD_TO_COLUMN.items() if col in columns
    }
    for col in SHOPIFY_REQUIRED_COLUMNS:
        if import_file.is_shopify_format and col not in columns:
            report.missing_required_columns.append(col)
            report.critical_errors.append(f"Required Shopify column '{col}' is missing.")

    handle_first_rows: set[str] = set()
    handle_seen_products: dict[str, int] = {}
    sku_seen: dict[str, int] = {}
    row_signatures: set[tuple] = set()
    products_changed: set[uuid.UUID] = set()
    image_alt_used: set[uuid.UUID] = set()

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8-sig" if import_file.has_bom else "utf-8",
                          newline="") as fh:
        writer = csv.writer(
            fh,
            delimiter=import_file.delimiter or ",",
            quotechar=import_file.quote_char or '"',
            quoting=csv.QUOTE_MINIMAL,
            lineterminator=import_file.line_ending or "\r\n",
        )
        writer.writerow(columns)

        offset = 0
        while True:
            rows = db.scalars(
                select(ImportRow)
                .where(ImportRow.import_file_id == import_file.id)
                .order_by(ImportRow.row_index)
                .offset(offset)
                .limit(EXPORT_CHUNK)
            ).all()
            if not rows:
                break
            offset += len(rows)

            for row in rows:
                raw = dict(row.raw_row)
                report.total_rows += 1
                if row.row_kind == "product":
                    report.total_products += 1
                elif row.row_kind == "variant":
                    report.total_variants += 1

                overlay = overlays.get(row.product_id) if row.product_id else None
                is_first_row_of_product = (
                    row.row_kind == "product"
                    and (row.handle or "") not in handle_first_rows
                )
                if row.handle and row.row_kind == "product":
                    handle_first_rows.add(row.handle)

                if overlay:
                    for fname, value in overlay.items():
                        col = field_columns_present.get(fname)
                        if col is None:
                            continue
                        if fname == "image_alt_text":
                            # Alt text applies to image-bearing rows once per row
                            if (raw.get("Image Src") or "").strip() and row.product_id not in image_alt_used:
                                if raw.get(col, "") != value:
                                    raw[col] = value
                                    report.changed_cells += 1
                                    report.changed_fields[fname] = report.changed_fields.get(fname, 0) + 1
                                    products_changed.add(row.product_id)
                                image_alt_used.add(row.product_id)
                            continue
                        if fname == "handle":
                            # Handle must change on EVERY row of the product,
                            # otherwise variants/images detach on re-import.
                            if raw.get(col, "") != value:
                                raw[col] = value
                                report.changed_cells += 1
                                if is_first_row_of_product:
                                    report.changed_fields[fname] = report.changed_fields.get(fname, 0) + 1
                                products_changed.add(row.product_id)
                            continue
                        if is_first_row_of_product:
                            if raw.get(col, "") != value:
                                raw[col] = value
                                report.changed_cells += 1
                                report.changed_fields[fname] = report.changed_fields.get(fname, 0) + 1
                                products_changed.add(row.product_id)

                # ── Validation accumulators (post-overlay values) ─────────
                out_handle = (raw.get("Handle") or row.handle or "").strip()
                if row.row_kind == "product" and out_handle:
                    handle_seen_products[out_handle] = handle_seen_products.get(out_handle, 0) + 1
                    if len(out_handle) > MAX_HANDLE_LENGTH * 2 or " " in out_handle or out_handle != out_handle.lower():
                        report.invalid_handles.append(out_handle)
                sku = (raw.get("Variant SKU") or "").strip()
                if sku:
                    sku_seen[sku] = sku_seen.get(sku, 0) + 1

                signature = (out_handle, sku, raw.get("Option1 Value", ""),
                             raw.get("Option2 Value", ""), raw.get("Option3 Value", ""),
                             raw.get("Image Src", ""))
                if any(signature) and signature in row_signatures:
                    report.duplicate_rows += 1
                row_signatures.add(signature)

                writer.writerow([raw.get(col, "") for col in columns])

    report.duplicate_handles = [h for h, n in handle_seen_products.items() if n > 1]
    report.duplicate_skus = [s for s, n in sku_seen.items() if n > 1]
    report.unchanged_products = max(0, report.total_products - len(products_changed))

    if report.duplicate_handles:
        report.critical_errors.append(
            f"{len(report.duplicate_handles)} duplicate handle(s) — Shopify would merge/overwrite products."
        )
    if report.invalid_handles:
        report.critical_errors.append(
            f"{len(report.invalid_handles)} invalid handle(s) (uppercase/spaces/too long)."
        )
    if report.duplicate_skus:
        report.warnings.append(f"{len(report.duplicate_skus)} SKU(s) appear more than once.")
    if report.duplicate_rows:
        report.warnings.append(f"{report.duplicate_rows} row(s) look like duplicates.")

    return report
