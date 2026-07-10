"""Streaming CSV/XLSX import with byte-faithful row preservation (spec §6B, §18).

Every original row is stored verbatim in `import_rows.raw_row` (original column
name → original cell string). Products/variants/images are *additionally*
normalized into relational tables. Exports later replay the raw rows, so
nothing the parser misunderstands can ever corrupt an export.
"""
from __future__ import annotations

import csv
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import insert
from sqlalchemy.orm import Session

from app.models.enums import ProductSource, RowKind
from app.models.imports import ImportBatch, ImportFile, ImportRow
from app.models.product import Product, ProductImage, ProductVariant
from app.services.csv_sniffer import SniffResult

BATCH_SIZE = 1000

# csv defaults to 128k field limit; Shopify descriptions can exceed it
csv.field_size_limit(10 * 1024 * 1024)


def iter_raw_rows(path: str | Path, sniff: SniffResult) -> Iterator[dict[str, str]]:
    """Yield each data row as {original column -> exact cell string}."""
    if sniff.is_excel:
        yield from _iter_excel_rows(path, sniff)
        return
    with open(path, encoding=sniff.encoding, newline="") as fh:
        reader = csv.reader(fh, delimiter=sniff.delimiter, quotechar=sniff.quote_char or '"')
        for i, row in enumerate(reader):
            if i <= sniff.header_row_index:
                continue
            if not any(cell.strip() for cell in row):
                continue
            cells = dict(zip(sniff.columns, row))
            # A row longer than the header keeps its overflow cells too
            for j in range(len(sniff.columns), len(row)):
                cells[f"__extra_{j}"] = row[j]
            # Rows shorter than the header get empty strings for missing columns
            for col in sniff.columns:
                cells.setdefault(col, "")
            yield cells


def _iter_excel_rows(path: str | Path, sniff: SniffResult) -> Iterator[dict[str, str]]:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    try:
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            if i <= sniff.header_row_index:
                continue
            values = ["" if v is None else str(v) for v in row]
            if not any(v.strip() for v in values):
                continue
            cells = dict(zip(sniff.columns, values))
            for col in sniff.columns:
                cells.setdefault(col, "")
            yield cells
    finally:
        wb.close()


def classify_row(cells: dict[str, str], sniff: SniffResult, seen_handles: set[str]) -> str:
    """Shopify layout: first row of a handle = product; later rows are variants
    or image-only rows. Non-Shopify custom files: every row is a product."""
    if not sniff.is_shopify_format:
        return RowKind.PRODUCT
    handle = (cells.get("Handle") or "").strip()
    if not handle:
        return RowKind.UNKNOWN
    if handle not in seen_handles:
        return RowKind.PRODUCT
    has_variant_data = any(
        (cells.get(k) or "").strip()
        for k in ("Variant SKU", "Option1 Value", "Option2 Value", "Option3 Value",
                  "Variant Price", "Variant Barcode")
    )
    if has_variant_data:
        return RowKind.VARIANT
    if (cells.get("Image Src") or "").strip():
        return RowKind.IMAGE_ONLY
    return RowKind.UNKNOWN


@dataclass
class ImportCounters:
    rows: int = 0
    products: int = 0
    variants: int = 0
    images: int = 0
    errors: list[dict] = field(default_factory=list)


def _parse_tags(raw: str) -> list[str]:
    return [t.strip() for t in raw.split(",") if t.strip()] if raw else []


def _int_or_none(raw: str) -> int | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    try:
        return int(float(raw))
    except ValueError:
        return None


def _bool_or_none(raw: str) -> bool | None:
    raw = (raw or "").strip().lower()
    if raw in ("true", "yes", "1"):
        return True
    if raw in ("false", "no", "0"):
        return False
    return None


def run_import(
    db: Session,
    import_file: ImportFile,
    batch: ImportBatch,
    sniff: SniffResult,
    store_id: uuid.UUID | None,
    progress_cb=None,
) -> ImportCounters:
    """Stream the file into import_rows + normalized product tables.

    Commits in BATCH_SIZE chunks so a worker restart resumes cleanly: rows
    already committed for this batch are deleted first (idempotent re-run).
    """
    counters = ImportCounters()

    # Idempotent restart: wipe any partial output of this batch, then re-run.
    db.execute(
        ImportRow.__table__.delete().where(ImportRow.import_file_id == import_file.id)
    )
    existing = db.query(Product.id).filter(Product.import_batch_id == batch.id).all()
    if existing:
        db.query(Product).filter(Product.import_batch_id == batch.id).delete()
    db.commit()

    seen_handles: set[str] = set()
    products_by_handle: dict[str, uuid.UUID] = {}  # ids only: bounded memory at 100k+
    row_buffer: list[dict] = []
    image_positions: dict[uuid.UUID, int] = {}
    variant_positions: dict[uuid.UUID, int] = {}

    def flush_rows() -> None:
        if row_buffer:
            db.execute(insert(ImportRow.__table__), row_buffer)
            row_buffer.clear()

    for row_index, cells in enumerate(iter_raw_rows(import_file.storage_path, sniff)):
        counters.rows += 1
        try:
            kind = classify_row(cells, sniff, seen_handles)
            product_id = None
            variant_id = None
            handle_val = (cells.get(sniff.handle_column or "") or "").strip() or None
            sku_val = (cells.get(sniff.sku_column or "") or "").strip() or None

            if sniff.is_shopify_format:
                if kind == RowKind.PRODUCT and handle_val:
                    seen_handles.add(handle_val)
                    created = _create_shopify_product(
                        db, cells, handle_val, store_id, import_file.id, batch.id
                    )
                    products_by_handle[handle_val] = created.id
                    counters.products += 1
                    product_id = created.id
                    if any((cells.get(k) or "").strip() for k in
                           ("Variant SKU", "Variant Price", "Option1 Value")):
                        variant_positions[created.id] = 1
                        variant = _create_variant(db, cells, created.id, position=1)
                        counters.variants += 1
                        variant_id = variant.id
                    if (cells.get("Image Src") or "").strip():
                        _create_image(db, cells, created.id, image_positions)
                        counters.images += 1
                elif kind in (RowKind.VARIANT, RowKind.IMAGE_ONLY, RowKind.UNKNOWN) and handle_val:
                    owner_id = products_by_handle.get(handle_val)
                    if owner_id is None:
                        counters.errors.append(
                            {"row": row_index, "error": f"variant/image row references unknown handle '{handle_val}'"}
                        )
                    else:
                        product_id = owner_id
                        if kind == RowKind.VARIANT:
                            variant_positions[owner_id] = variant_positions.get(owner_id, 0) + 1
                            variant = _create_variant(
                                db, cells, owner_id, position=variant_positions[owner_id]
                            )
                            counters.variants += 1
                            variant_id = variant.id
                        if (cells.get("Image Src") or "").strip():
                            _create_image(db, cells, owner_id, image_positions)
                            counters.images += 1
            else:
                product = _create_custom_product(
                    db, cells, sniff, store_id, import_file.id, batch.id
                )
                counters.products += 1
                product_id = product.id

            row_buffer.append(
                {
                    "id": uuid.uuid4(),
                    "import_file_id": import_file.id,
                    "row_index": row_index,
                    "row_kind": kind,
                    "handle": handle_val,
                    "sku": sku_val,
                    "product_id": product_id,
                    "variant_id": variant_id,
                    "raw_row": cells,
                }
            )
        except Exception as exc:  # keep importing; report the row
            counters.errors.append({"row": row_index, "error": str(exc)[:500]})

        if len(row_buffer) >= BATCH_SIZE:
            flush_rows()
            db.commit()
            if progress_cb:
                progress_cb(counters)

    flush_rows()
    db.commit()
    return counters


def _create_shopify_product(
    db: Session, cells: dict, handle: str, store_id, import_file_id, batch_id
) -> Product:
    product = Product(
        store_id=store_id,
        import_file_id=import_file_id,
        import_batch_id=batch_id,
        source=ProductSource.CSV,
        handle=handle,
        title=(cells.get("Title") or "").strip() or None,
        body_html=cells.get("Body (HTML)") or None,
        vendor=(cells.get("Vendor") or "").strip() or None,
        brand=(cells.get("Vendor") or "").strip() or None,
        product_type=(cells.get("Type") or "").strip() or None,
        category=(cells.get("Product Category") or "").strip() or None,
        tags=_parse_tags(cells.get("Tags") or ""),
        status=(cells.get("Status") or "").strip().lower() or None,
        published=_bool_or_none(cells.get("Published") or ""),
        seo_title=(cells.get("SEO Title") or "").strip() or None,
        seo_description=(cells.get("SEO Description") or "").strip() or None,
        options=[
            {"name": (cells.get(f"Option{i} Name") or "").strip()}
            for i in (1, 2, 3)
            if (cells.get(f"Option{i} Name") or "").strip()
        ] or None,
    )
    db.add(product)
    db.flush()
    return product


def _create_variant(db: Session, cells: dict, product_id, position: int) -> ProductVariant:
    variant = ProductVariant(
        product_id=product_id,
        position=position,
        sku=(cells.get("Variant SKU") or "").strip() or None,
        barcode=(cells.get("Variant Barcode") or "").strip() or None,
        price=(cells.get("Variant Price") or "").strip() or None,
        compare_at_price=(cells.get("Variant Compare At Price") or "").strip() or None,
        option1=(cells.get("Option1 Value") or "").strip() or None,
        option2=(cells.get("Option2 Value") or "").strip() or None,
        option3=(cells.get("Option3 Value") or "").strip() or None,
        inventory_quantity=_int_or_none(cells.get("Variant Inventory Qty") or ""),
        inventory_policy=(cells.get("Variant Inventory Policy") or "").strip() or None,
        weight=(cells.get("Variant Grams") or "").strip() or None,
        weight_unit=(cells.get("Variant Weight Unit") or "").strip() or None,
        requires_shipping=_bool_or_none(cells.get("Variant Requires Shipping") or ""),
        taxable=_bool_or_none(cells.get("Variant Taxable") or ""),
    )
    db.add(variant)
    db.flush()
    return variant


def _create_image(db: Session, cells: dict, product_id, positions: dict) -> ProductImage:
    positions[product_id] = positions.get(product_id, 0) + 1
    declared = _int_or_none(cells.get("Image Position") or "")
    image = ProductImage(
        product_id=product_id,
        src=(cells.get("Image Src") or "").strip(),
        position=declared or positions[product_id],
        alt_text=(cells.get("Image Alt Text") or "").strip() or None,
    )
    db.add(image)
    db.flush()
    return image


CUSTOM_FIELD_HINTS = {
    "title": ("title", "name", "product name", "product title"),
    "body_html": ("description", "body", "body (html)", "product description", "long description"),
    "vendor": ("vendor", "brand", "manufacturer"),
    "product_type": ("type", "product type", "category"),
    "seo_title": ("seo title", "meta title"),
    "seo_description": ("seo description", "meta description"),
}


def _create_custom_product(
    db: Session, cells: dict, sniff: SniffResult, store_id, import_file_id, batch_id
) -> Product:
    lowered = {k.lower().strip(): k for k in cells}

    def get(hints: tuple[str, ...]) -> str | None:
        for h in hints:
            if h in lowered:
                v = (cells.get(lowered[h]) or "").strip()
                if v:
                    return v
        return None

    handle = (cells.get(sniff.handle_column or "") or "").strip() or None
    product = Product(
        store_id=store_id,
        import_file_id=import_file_id,
        import_batch_id=batch_id,
        source=ProductSource.CSV,
        handle=handle,
        title=get(CUSTOM_FIELD_HINTS["title"]),
        body_html=get(CUSTOM_FIELD_HINTS["body_html"]),
        vendor=get(CUSTOM_FIELD_HINTS["vendor"]),
        brand=get(CUSTOM_FIELD_HINTS["vendor"]),
        product_type=get(CUSTOM_FIELD_HINTS["product_type"]),
        seo_title=get(CUSTOM_FIELD_HINTS["seo_title"]),
        seo_description=get(CUSTOM_FIELD_HINTS["seo_description"]),
    )
    db.add(product)
    db.flush()
    sku = (cells.get(sniff.sku_column or "") or "").strip() or None
    if sku:
        db.add(ProductVariant(product_id=product.id, position=1, sku=sku))
        db.flush()
    return product
