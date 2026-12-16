import os
import sys
import tempfile

import pytest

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
    if "mathutrice.app" not in sys.modules:
        os.environ.update(
            TEST_SETTINGS,
            DATABASE_URL=f"sqlite:///{tempfile.mkdtemp()}/mathutrice.db",
        )
    from mathutrice import app as module

    module.create_db_and_tables()
    return module
