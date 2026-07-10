from app.services.ai.prompts import (
    render_correction_prompt,
)


class TestCorrectionPrompt:
    def test_includes_errors_and_fields(self):
        prompt = render_correction_prompt(
            ["title", "seo_title"],
            ["'seo_title' is too long (85 > 70 chars)"],
            '{"title": "ok", "seo_title": "way too long..."}',
        )
        assert "too long" in prompt
        assert "title, seo_title" in prompt
        assert "way too long" in prompt

    def test_truncates_huge_previous_output(self):
        prompt = render_correction_prompt(["title"], ["bad"], "x" * 50_000)
        assert len(prompt) < 10_000
