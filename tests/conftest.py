import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine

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


@pytest.fixture
def db(app, tmp_path):
    from mathutrice.database import get_session

    engine = create_engine(f"sqlite:///{tmp_path}/test.db")
    SQLModel.metadata.create_all(engine)

    def session_of_this_test():
        with Session(engine) as session:
            yield session

    app.app.dependency_overrides[get_session] = session_of_this_test
    with Session(engine) as session:
        yield session
    del app.app.dependency_overrides[get_session]
    engine.dispose()


@pytest.fixture
def browser(app, db, monkeypatch):
    from mathutrice import settings
    from mathutrice.templating import templates

    monkeypatch.setattr(settings, "DEV_LOGIN_KEY", None)
    monkeypatch.setitem(templates.env.globals, "dev_login_key_set", False)
    return TestClient(app.app, follow_redirects=False)
