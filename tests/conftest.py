"""What the pytest tests share: the application, imported once per test run.

mathutrice.app reads its settings at import time, and a process imports it
once. When another test module has already imported it with settings of its
own (test_production_signals.py does), those stay: the tests here need only
AUTH_MODE=dev, a session secret and a database, which every such module sets.

Run with: uv run pytest
"""

import os
import sys
import tempfile

import pytest

# A file, not an in-memory database: the chat answers from a worker thread, and
# an in-memory SQLite database is empty in every thread but the one that made it.
# dotenv is off, so a contributor's own .env changes nothing here.
TEST_SETTINGS = {
    "PYTHON_DOTENV_DISABLED": "1",
    "SESSION_SECRET": "test-session-secret",
    "AUTH_MODE": "dev",
    "LLM_BASE_URL": "http://llm.invalid/v1",
    "LLM_API_KEY": "k",
    "LLM_MODEL": "m",
}


@pytest.fixture(scope="session")
def app():
    """The mathutrice.app module, its tables created."""
    if "mathutrice.app" not in sys.modules:
        os.environ.update(
            TEST_SETTINGS,
            DATABASE_URL=f"sqlite:///{tempfile.mkdtemp()}/mathutrice.db",
        )
    from mathutrice import app as module

    module.create_db_and_tables()
    return module
