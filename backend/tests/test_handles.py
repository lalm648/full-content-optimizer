from app.services.handles import analyze_handle, dedupe_handle, generate_handle, slugify


class TestSlugify:
    def test_basic(self):
        assert slugify("Aurora Merino Wool Sweater") == "aurora-merino-wool-sweater"

    def test_transliteration(self):
        assert slugify("Škoda Öl für Kinder") == "skoda-ol-fur-kinder"

    def test_special_chars_and_apostrophes(self):
        assert slugify("Men's 100% Cotton T-Shirt!") == "mens-100-cotton-t-shirt"

    def test_never_cuts_mid_word(self):
        slug = slugify("alpha bravo charlie delta echo", max_length=15)
        assert slug == "alpha-bravo"
        assert len(slug) <= 15

    def test_empty(self):
        assert slugify("") == ""


class TestGenerateHandle:
    def test_includes_brand_and_drops_stop_words(self):
        handle = generate_handle("The Best Sweater for the Winter", brand="Northwind")
        assert handle.startswith("northwind")
        assert "the" not in handle.split("-")
        assert "for" not in handle.split("-")

    def test_preserves_model_numbers(self):
        handle = generate_handle("Wireless Router AX200 for Home", brand="Netlink")
        assert "ax200" in handle.split("-")

    def test_appends_color(self):
        handle = generate_handle("Merino Sweater", brand="Northwind",
                                 attributes={"color": "Navy"})
        assert handle.endswith("-navy")

    def test_dedup(self):
        taken = {"northwind-sweater", "northwind-sweater-2"}
        assert dedupe_handle("northwind-sweater", taken) == "northwind-sweater-3"

    def test_fallback_never_empty(self):
        assert generate_handle("", brand=None, product_type=None) == "product"


class TestAnalyzeHandle:
    def test_missing(self):
        assert analyze_handle(None, "Title", None) == ["missing_handle"]

    def test_uppercase_invalid(self):
        assert "invalid_handle_format" in analyze_handle("Bad-Handle", "t", None)

    def test_numeric_only(self):
        assert "numeric_only_handle" in analyze_handle("12345", "t", None)

    def test_sku_only(self):
        assert "handle_from_sku_only" in analyze_handle("nw-aur-nvy-s", "t", "NW-AUR-NVY-S")

    def test_healthy(self):
        assert analyze_handle("northwind-merino-sweater", "Northwind Merino Sweater",
                              "NW-1") == []
