"""Retry-safety: duplicate worker deliveries must never duplicate drafts."""
import uuid

import pytest

from app.services.ai.generate import compute_input_hash, idempotency_key
from tests.conftest import requires_db


class TestIdempotencyKey:
    def test_deterministic(self):
        pid, jid = uuid.uuid4(), uuid.uuid4()
        a = idempotency_key(pid, "title", 3, "llama3.1:8b", "hash", jid)
        b = idempotency_key(pid, "title", 3, "llama3.1:8b", "hash", jid)
        assert a == b

    def test_varies_by_every_component(self):
        pid, jid = uuid.uuid4(), uuid.uuid4()
        base = idempotency_key(pid, "title", 3, "m", "h", jid)
        assert idempotency_key(uuid.uuid4(), "title", 3, "m", "h", jid) != base
        assert idempotency_key(pid, "description", 3, "m", "h", jid) != base
        assert idempotency_key(pid, "title", 4, "m", "h", jid) != base
        assert idempotency_key(pid, "title", 3, "m2", "h", jid) != base
        assert idempotency_key(pid, "title", 3, "m", "h2", jid) != base
        assert idempotency_key(pid, "title", 3, "m", "h", uuid.uuid4()) != base
        assert idempotency_key(pid, "title", 3, "m", "h", jid, version_label=2) != base


@pytest.mark.integration
@requires_db
class TestPersistDraftsIdempotent:
    def test_double_persist_creates_one_row(self, db):
        from sqlalchemy import select
        from app.models.generation import GeneratedField, GenerationJob
        from app.models.product import Product
        from app.services.ai.generate import GenerationOutcome, persist_drafts
        from app.services.ai.base import CompletionResult
        from app.services.ai.guardrails import GuardrailResult
        from app.services.ai.prompts import RenderedPrompt
        from app.models.ai import AIModel, AIProvider

        provider = AIProvider(name="t", kind="ollama", base_url="http://x")
        db.add(provider)
        db.flush()
        model = AIModel(provider_id=provider.id, name="test-model")
        db.add(model)
        product = Product(title="Test product")
        db.add(product)
        db.flush()

        outcome = GenerationOutcome(
            values={"title": "New Title"},
            guardrails=GuardrailResult(ok=True),
            model=model,
            prompt=RenderedPrompt("s", "u", None, 1, []),
            completion=CompletionResult(text='{"title": "New Title"}'),
            correction_rounds=0,
        )
        job = GenerationJob(batch_id="test-batch", fields=["title"], options={})
        db.add(job)
        db.flush()
        job_id = job.id
        first = persist_drafts(db, product, outcome, job_id, None, "inputhash",
                               None, {})
        second = persist_drafts(db, product, outcome, job_id, None, "inputhash",
                                None, {})
        assert len(first) == len(second) == 1
        assert first[0].id == second[0].id
        rows = db.scalars(select(GeneratedField).where(
            GeneratedField.product_id == product.id)).all()
        assert len(rows) == 1
