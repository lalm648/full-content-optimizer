from pathlib import Path

from app.services.csv_sniffer import sniff_file


class TestSniffer:
    def test_shopify_fixture(self, fixtures_dir: Path):
        sniff = sniff_file(fixtures_dir / "shopify_products.csv")
        assert sniff.is_shopify_format
        assert sniff.delimiter == ","
        assert sniff.handle_column == "Handle"
        assert sniff.sku_column == "Variant SKU"
        assert "Custom Note" in sniff.columns          # custom column detected
        assert "Custom Note" in sniff.report["custom_columns"]

    def test_bom_detection(self, tmp_path: Path):
        f = tmp_path / "bom.csv"
        f.write_bytes(b"\xef\xbb\xbfname,sku\r\nWidget,001\r\n")
        sniff = sniff_file(f)
        assert sniff.has_bom
        assert sniff.encoding == "utf-8-sig"
        assert sniff.line_ending == "\r\n"
        assert sniff.columns == ["name", "sku"]

    def test_semicolon_delimiter(self, tmp_path: Path):
        f = tmp_path / "semi.csv"
        f.write_text("name;sku;price\nWidget;A1;9,99\nGadget;A2;19,99\n")
        sniff = sniff_file(f)
        assert sniff.delimiter == ";"
        assert not sniff.is_shopify_format
        assert sniff.sku_column == "sku"

    def test_custom_handle_column(self, tmp_path: Path):
        f = tmp_path / "custom.csv"
        f.write_text("Product Name,URL Key,Item Number\nWidget,widget-1,A1\n")
        sniff = sniff_file(f)
        assert sniff.handle_column == "URL Key"
        assert sniff.sku_column == "Item Number"
