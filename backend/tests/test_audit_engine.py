from app.services.audit_engine import (
    CorpusIndex,
    ProductSnapshot,
    audit_product,
    build_corpus_index,
    keyword_stuffing_ratio,
    strip_html,
)


def make_snapshot(**overrides) -> ProductSnapshot:
    base = dict(
        id="p1",
        title="Aurora Merino Wool Crewneck Sweater",
        body_html="<p>Knitted from 100% extra-fine merino wool by Northwind, the "
                  "Aurora crewneck keeps its shape wash after wash. It is naturally "
                  "breathable and resists odors on long days outside.</p>"
                  "<ul><li>100% merino wool</li><li>Machine washable</li>"
                  "<li>Regular fit for effortless layering</li></ul>",
        vendor="Northwind",
        brand="Northwind",
        product_type="Sweaters",
        category="Apparel > Sweaters",
        tags=["merino", "wool"],
        handle="aurora-merino-wool-crewneck-sweater",
        seo_title="Aurora Merino Wool Crewneck Sweater | Northwind Apparel Co",
        seo_description="Extra-fine merino wool crewneck sweater. Breathable, machine "
                        "washable, and built to keep its shape season after season.",
        facts={"color": "navy", "material": "merino wool", "size": "S-XL"},
        images=[{"src": "a.jpg", "alt_text": "Navy merino sweater front view"}],
        variants=[{"sku": "NW-1", "barcode": "123", "option1": "S",
                   "option2": None, "option3": None}],
        metafields_count=2,
    )
    base.update(overrides)
    return ProductSnapshot(**base)


class TestDetectors:
    def test_healthy_product_scores_high(self):
        result = audit_product(make_snapshot())
        assert result.overall_score >= 80
        assert not [i for i in result.issues if i.severity == "critical"]

    def test_missing_title_is_critical(self):
        result = audit_product(make_snapshot(title=None))
        assert any(i.code == "missing_title" and i.severity == "critical"
                   for i in result.issues)

    def test_missing_description(self):
        result = audit_product(make_snapshot(body_html=None))
        assert any(i.code == "missing_description" for i in result.issues)
        assert result.completeness_score < 100

    def test_placeholder_content(self):
        result = audit_product(make_snapshot(body_html="<p>Coming soon</p>"))
        assert any(i.code == "placeholder_content" for i in result.issues)

    def test_color_contradiction(self):
        result = audit_product(make_snapshot(
            body_html="<p>" + "This beautiful red sweater is lovely. " * 10 + "</p>",
            facts={"color": "navy"},
        ))
        assert any(i.code == "contradicts_product_data" for i in result.issues)

    def test_duplicate_sku_within_product(self):
        result = audit_product(make_snapshot(variants=[
            {"sku": "X", "barcode": None, "option1": "S", "option2": None, "option3": None},
            {"sku": "X", "barcode": None, "option1": "M", "option2": None, "option3": None},
        ]))
        assert any(i.code == "duplicate_sku" and i.severity == "critical"
                   for i in result.issues)

    def test_missing_alt_text(self):
        result = audit_product(make_snapshot(images=[
            {"src": "a.jpg", "alt_text": "ok"}, {"src": "b.jpg", "alt_text": ""},
        ]))
        assert any(i.code == "missing_alt_text" for i in result.issues)

    def test_generic_alt_text(self):
        result = audit_product(make_snapshot(images=[
            {"src": "a.jpg", "alt_text": "image"}]))
        assert any(i.code == "generic_alt_text" for i in result.issues)

    def test_seo_title_too_long(self):
        result = audit_product(make_snapshot(seo_title="x" * 90))
        assert any(i.code == "seo_title_too_long" for i in result.issues)


class TestCorpusDuplicates:
    def test_duplicate_title_across_products(self):
        corpus = build_corpus_index([
            {"title": "Same Title", "description_text": "a", "seo_title": None,
             "seo_description": None, "handle": "h1", "skus": [], "barcodes": []},
            {"title": "Same Title", "description_text": "b", "seo_title": None,
             "seo_description": None, "handle": "h2", "skus": [], "barcodes": []},
        ])
        result = audit_product(make_snapshot(title="Same Title"), corpus)
        assert any(i.code == "duplicate_title" for i in result.issues)

    def test_duplicate_handle_is_critical(self):
        corpus = CorpusIndex(handle_counts={"aurora-merino-wool-crewneck-sweater": 2})
        result = audit_product(make_snapshot(), corpus)
        assert any(i.code == "duplicate_handle" and i.severity == "critical"
                   for i in result.issues)


class TestHelpers:
    def test_strip_html(self):
        assert strip_html("<p>Hello <b>world</b></p>") == "Hello world"

    def test_keyword_stuffing(self):
        stuffed = ("sweater " * 30) + ("with warm comfort style quality fabric " * 3)
        assert keyword_stuffing_ratio(stuffed) > 0.09
        normal = ("Different words appear throughout this text about clothing "
                  "layers warmth knitting comfort style quality fabrics seasons ")
        assert keyword_stuffing_ratio(normal * 3) <= 0.2
