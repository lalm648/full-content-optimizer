"""Test setup.

Unit tests (guardrails, audit engine, handles, sniffer, prompt rendering) run
with no services. Integration tests need PostgreSQL and are enabled by setting
CATALYST_TEST_DB, e.g.:

    export CATALYST_TEST_DB=postgresql+psycopg://catalyst:catalyst@localhost:5432/catalyst_test
    pytest -m integration
"""
import os
from pathlib import Path

import pytest

os.environ.setdefault("ENCRYPTION_KEY", "fq8f2v0Zx0M4l0S2b8Qh1n5Yt7Rj9Kd3W6e1P4a8C0g=")
os.environ.setdefault("SECRET_KEY", "test-secret-key")

FIXTURES = Path(__file__).parent / "fixtures"

TEST_DB = os.environ.get("CATALYST_TEST_DB")

requires_db = pytest.mark.skipif(
    not TEST_DB, reason="set CATALYST_TEST_DB to run integration tests"
)


def pytest_configure(config):
    config.addinivalue_line("markers", "integration: needs PostgreSQL (CATALYST_TEST_DB)")


@pytest.fixture(scope="session")
def db_engine():
    if not TEST_DB:
        pytest.skip("CATALYST_TEST_DB not set")
    from sqlalchemy import create_engine

    from app.db.base import Base
    import app.models  # noqa: F401

    engine = create_engine(TEST_DB)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture()
def db(db_engine):
    from sqlalchemy.orm import sessionmaker

    connection = db_engine.connect()
    transaction = connection.begin()
    Session = sessionmaker(bind=connection, expire_on_commit=False,
                           join_transaction_mode="create_savepoint")
    session = Session()
    yield session
    session.close()
    transaction.rollback()
    connection.close()


@pytest.fixture()
def fixtures_dir() -> Path:
    return FIXTURES
