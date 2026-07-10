"""Integration tests for the critical CSV preservation guarantees (spec §18, §29).

Needs PostgreSQL: export CATALYST_TEST_DB=postgresql+psycopg://.../catalyst_test
"""
import csv
import shutil
import uuid
from pathlib import Path

import pytest

from tests.conftest import requires_db

pytestmark = [pytest.mark.integration, requires_db]


@pytest.fixture()
def imported(db, fixtures_dir, tmp_path):
    """Import the Shopify fixture and return (import_file, batch, counters)."""
    from app.models.enums import JobStatus
    from app.models.imports import ImportBatch, ImportFile
    from app.services.csv_import import run_import
    from app.services.csv_sniffer import sniff_file

    src = tmp_path / "shopify_products.csv"
    shutil.copy(fixtures_dir / "shopify_products.csv", src)
    sniff = sniff_file(src)
    import_file = ImportFile(
        original_filename=src.name, storage_path=str(src), sha256="x" * 64,
        size_bytes=src.stat().st_size, mime_type="text/csv",
        encoding=sniff.encoding, has_bom=sniff.has_bom, delimiter=sniff.delimiter,
        quote_char=sniff.quote_char, line_ending=sniff.line_ending,
        header_row_index=sniff.header_row_index, columns=sniff.columns,
        is_shopify_format=sniff.is_shopify_format,
        handle_column=sniff.handle_column, sku_column=sniff.sku_column,
    )
    db.add(import_file)
    db.flush()
    batch = ImportBatch(import_file_id=import_file.id, source="csv",
                        status=JobStatus.RUNNING)
    db.add(batch)
    db.flush()
    counters = run_import(db, import_file, batch, sniff, store_id=None)
    return import_file, batch, counters


class TestImportStructure:
    def test_counts(self, imported):
        _, _, counters = imported
        assert counters.rows == 6
        assert counters.products == 3       # aurora, trailhead, leading-zero
        assert counters.variants == 5       # 3 aurora + trailhead + leading-zero
        assert counters.images == 3
        assert counters.errors == []

    def test_variant_rows_connected_to_right_product(self, db, imported):
        from sqlalchemy import select
        from app.models.product import Product, ProductVariant
        aurora = db.scalars(select(Product).where(Product.handle == "aurora-sweater")).one()
        skus = {v.sku for v in db.scalars(
            select(ProductVariant).where(ProductVariant.product_id == aurora.id))}
        assert skus == {"NW-AUR-NVY-S", "NW-AUR-NVY-M", "NW-AUR-NVY-L"}

    def test_image_only_row_preserved(self, db, imported):
        from sqlalchemy import select
        from app.models.imports import ImportRow
        import_file, _, _ = imported
        image_rows = db.scalars(select(ImportRow).where(
            ImportRow.import_file_id == import_file.id,
            ImportRow.row_kind == "image_only")).all()
        assert len(image_rows) == 1
        assert image_rows[0].raw_row["Image Src"].endswith("aurora-2.jpg")

    def test_leading_zero_sku_preserved(self, db, imported):
        from sqlalchemy import select
        from app.models.product import ProductVariant
        v = db.scalars(select(ProductVariant).where(
            ProductVariant.sku == "0001234")).one()
        assert v.sku == "0001234"          # leading zeros intact


class TestExportRoundTrip:
    def _export(self, db, import_file, tmp_path, allowlist=None):
        from app.services.csv_export import export_import_file
        out = tmp_path / "out.csv"
        report = export_import_file(db, import_file, out, allowlist)
        return out, report

    def _read(self, path: Path) -> list[dict]:
        with path.open(encoding="utf-8", newline="") as fh:
            return list(csv.DictReader(fh))

    def test_unmodified_roundtrip_is_identical(self, db, imported, tmp_path,
                                               fixtures_dir):
        """No approvals → every row and cell survives byte-for-byte."""
        import_file, _, _ = imported
        out, report = self._export(db, import_file, tmp_path)
        original = self._read(fixtures_dir / "shopify_products.csv")
        exported = self._read(out)
        assert report.changed_cells == 0
        assert len(exported) == len(original)
        for orig_row, exp_row in zip(original, exported):
            for col, value in orig_row.items():
                assert exp_row.get(col, "") == value, f"column {col!r} changed"

    def test_only_approved_fields_change(self, db, imported, tmp_path):
        from datetime import UTC, datetime
        from sqlalchemy import select
        from app.models.enums import FieldStatus
        from app.models.generation import GeneratedField
        from app.models.product import Product

        import_file, _, _ = imported
        trailhead = db.scalars(select(Product).where(
            Product.handle == "trailhead-pack")).one()

        # A draft (NOT approved) must never reach the export
        db.add(GeneratedField(
            product_id=trailhead.id, field_name="title",
            original_value=trailhead.title, generated_value="DRAFT TITLE",
            status=FieldStatus.NEEDS_REVIEW, idempotency_key=uuid.uuid4().hex,
        ))
        # An approved description SHOULD reach the export
        db.add(GeneratedField(
            product_id=trailhead.id, field_name="description",
            original_value=None,
            generated_value="<p>Approved new description.</p>",
            status=FieldStatus.APPROVED, idempotency_key=uuid.uuid4().hex,
            approved_at=datetime.now(UTC),
        ))
        db.flush()

        out, report = self._export(db, import_file, tmp_path)
        rows = self._read(out)
        trailhead_row = next(r for r in rows if r["Handle"] == "trailhead-pack")
        assert trailhead_row["Title"] == "Trailhead 28L Backpack"   # draft NOT applied
        assert trailhead_row["Body (HTML)"] == "<p>Approved new description.</p>"
        assert report.changed_fields == {"description": 1}

    def test_handle_change_applies_to_all_product_rows(self, db, imported, tmp_path):
        from datetime import UTC, datetime
        from sqlalchemy import select
        from app.models.enums import FieldStatus
        from app.models.generation import GeneratedField
        from app.models.product import Product

        import_file, _, _ = imported
        aurora = db.scalars(select(Product).where(
            Product.handle == "aurora-sweater")).one()
        db.add(GeneratedField(
            product_id=aurora.id, field_name="handle",
            original_value="aurora-sweater",
            generated_value="northwind-aurora-merino-sweater",
            status=FieldStatus.APPROVED, idempotency_key=uuid.uuid4().hex,
            approved_at=datetime.now(UTC),
        ))
        db.flush()
        out, _ = self._export(db, import_file, tmp_path)
        rows = self._read(out)
        aurora_rows = [r for r in rows
                       if r["Handle"] == "northwind-aurora-merino-sweater"]
        # product row + 2 variant rows + 1 image row all move together
        assert len(aurora_rows) == 4
        assert not any(r["Handle"] == "aurora-sweater" for r in rows)

    def test_custom_column_and_quoting_preserved(self, db, imported, tmp_path):
        import_file, _, _ = imported
        out, _ = self._export(db, import_file, tmp_path)
        rows = self._read(out)
        trailhead = next(r for r in rows if r["Handle"] == "trailhead-pack")
        assert trailhead["Custom Note"] == "note, with comma"
        zero = next(r for r in rows if r["Handle"] == "leading-zero-sku")
        assert zero["Variant SKU"] == "0001234"
        assert '"0001234"' in zero["Body (HTML)"]  # embedded quotes intact

    def test_duplicate_handle_blocks_shopify_ready(self, db, imported, tmp_path):
        from datetime import UTC, datetime
        from sqlalchemy import select
        from app.models.enums import FieldStatus
        from app.models.generation import GeneratedField
        from app.models.product import Product

        import_file, _, _ = imported
        trailhead = db.scalars(select(Product).where(
            Product.handle == "trailhead-pack")).one()
        db.add(GeneratedField(
            product_id=trailhead.id, field_name="handle",
            original_value="trailhead-pack", generated_value="aurora-sweater",
            status=FieldStatus.APPROVED, idempotency_key=uuid.uuid4().hex,
            approved_at=datetime.now(UTC),
        ))
        db.flush()
        _, report = self._export(db, import_file, tmp_path)
        assert not report.is_shopify_ready
        assert report.duplicate_handles == ["aurora-sweater"]


class TestOriginalFileUntouched:
    def test_source_file_not_modified(self, db, imported, tmp_path, fixtures_dir):
        import_file, _, _ = imported
        original_bytes = Path(import_file.storage_path).read_bytes()
        fixture_bytes = (fixtures_dir / "shopify_products.csv").read_bytes()
        assert original_bytes == fixture_bytes
