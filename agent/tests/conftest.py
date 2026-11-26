"""
Test configuration.

The settings singleton is built at import time, so the environment has to
be fixed before anything under `app.` is imported. Values point at a
throwaway `_eval` database and a dummy API key: every test in this suite
replaces the LLM, the retriever and the web search with doubles, so
nothing here should ever open a socket. If a test does reach the network
or the database, that is the bug — not a missing credential.
"""
import os

# Plain "postgresql://" so SQLAlchemy picks the installed psycopg2
# driver: create_engine() imports the DBAPI eagerly, so naming a driver
# that is not installed fails at import even though no test connects.
os.environ["DATABASE_URL"] = (
    "postgresql://test:test@localhost:5432/error_fixer_eval"
)
os.environ["GROQ_API_KEY"] = "test-key-never-used"

import pytest  # noqa: E402  (must follow the environment setup above)


@pytest.fixture(autouse=True)
def restore_settings():
    """
    Undo every settings mutation after each test.

    `apply_config()` and the tests both write to the settings singleton,
    which outlives any single test. Without this, the order tests run in
    would decide what they measure.
    """
    from app.core.config import Settings, settings

    saved = {name: getattr(settings, name) for name in Settings.model_fields}
    yield
    for name, value in saved.items():
        setattr(settings, name, value)
