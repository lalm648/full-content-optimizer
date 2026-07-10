import json

from app.services.ai.guardrails import parse_model_json, validate_output


def wrap(payload: dict) -> str:
    return json.dumps(payload)


GOOD_DESCRIPTION = (
    "<p>Knitted from extra-fine merino wool, this navy crewneck from Northwind "
    "keeps its shape wash after wash and breathes naturally on long days.</p>"
    "<ul><li>Extra-fine merino wool</li><li>Machine washable on the wool cycle</li>"
    "<li>Regular fit that layers easily</li></ul>"
)


class TestParsing:
    def test_plain_json(self):
        assert parse_model_json('{"a": 1}') == {"a": 1}

    def test_code_fences(self):
        assert parse_model_json('```json\n{"a": 1}\n```') == {"a": 1}

    def test_json_with_prefix_text(self):
        assert parse_model_json('Sure! {"a": 1}') == {"a": 1}

    def test_garbage_raises(self):
        import pytest
        with pytest.raises(ValueError):
            parse_model_json("not json at all")


class TestValidation:
    def test_valid_output_passes(self):
        result = validate_output(
            wrap({"title": "Northwind Aurora Merino Wool Crewneck Sweater",
                  "description": GOOD_DESCRIPTION}),
            ["title", "description"],
            product_facts={"color": "navy", "material": "merino wool"},
            brand="Northwind",
        )
        assert result.ok, result.errors
        assert "title" in result.values and "description" in result.values

    def test_missing_required_field(self):
        result = validate_output(wrap({"title": "Something Nice Here"}),
                                 ["title", "description"])
        assert not result.ok
        assert any("description" in e for e in result.errors)

    def test_placeholder_rejected(self):
        result = validate_output(
            wrap({"title": "Lorem ipsum placeholder title here"}), ["title"])
        assert not result.ok

    def test_prompt_leak_rejected(self):
        result = validate_output(
            wrap({"description": "<p>As an AI, I cannot verify this product, "
                                 "but here is the JSON you asked for.</p>" * 3}),
            ["description"])
        assert not result.ok

    def test_seo_title_length_enforced(self):
        result = validate_output(wrap({"seo_title": "Too short"}), ["seo_title"])
        assert not result.ok
        result = validate_output(wrap({"seo_title": "x" * 100}), ["seo_title"])
        assert not result.ok

    def test_invalid_handle_format(self):
        result = validate_output(wrap({"handle": "Bad Handle!"}), ["handle"])
        assert not result.ok

    def test_handle_collision(self):
        result = validate_output(wrap({"handle": "existing-handle"}), ["handle"],
                                 taken_handles={"existing-handle"})
        assert not result.ok

    def test_unsupported_claims_rejected(self):
        result = validate_output(
            wrap({"description": "<p>This award-winning sweater comes with a "
                                 "lifetime warranty and is clinically proven to "
                                 "keep you warm in every winter storm you face."
                                 "</p><p>It layers beautifully over shirts.</p>"}),
            ["description"], product_facts={"material": "wool"})
        assert not result.ok
        assert any("unsupported claims" in e for e in result.errors)

    def test_fact_contradiction_rejected(self):
        result = validate_output(
            wrap({"description": "<p>" + "This gorgeous red pullover suits any "
                                          "wardrobe and layers well. " * 5 + "</p>"}),
            ["description"], product_facts={"color": "navy"})
        assert not result.ok
        assert any("color" in e for e in result.errors)

    def test_unsupported_html_rejected(self):
        result = validate_output(
            wrap({"description": "<script>alert(1)</script><p>" +
                                 "Nice merino sweater for cold days outside. " * 5 +
                                 "</p>"}),
            ["description"])
        assert not result.ok
        assert any("HTML" in e for e in result.errors)

    def test_list_fields_normalized(self):
        result = validate_output(
            wrap({"tags": ["wool", "sweater", "winter", "merino", "warm"]}), ["tags"])
        assert result.ok, result.errors
        assert json.loads(result.values["tags"]) == ["wool", "sweater", "winter",
                                                     "merino", "warm"]

    def test_extra_keys_ignored_with_warning(self):
        result = validate_output(
            wrap({"title": "Northwind Aurora Merino Sweater Navy",
                  "price": "999.00", "sku": "HACKED"}),
            ["title"])
        assert result.ok
        assert "price" not in result.values and "sku" not in result.values
        assert any("extra keys" in w for w in result.warnings)
