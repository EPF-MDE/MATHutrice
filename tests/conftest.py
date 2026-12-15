import os
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
import uvicorn
from fastapi.testclient import TestClient
from sqlmodel import Session, create_engine, text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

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
def engine(tmp_path):
    url = os.environ.get("TEST_POSTGRES_URL")

    if not url:
        engine = create_engine(f"sqlite:///{tmp_path}/test.db")
        yield engine
        engine.dispose()
        return

    schema = f"test_{uuid4().hex}"
    server = create_engine(url)
    with server.begin() as connection:
        connection.execute(text(f"CREATE SCHEMA {schema}"))

    engine = create_engine(
        url, connect_args={"options": f"-csearch_path={schema}"}
    )
    yield engine
    engine.dispose()

    with server.begin() as connection:
        connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    server.dispose()


@pytest.fixture
def db(app, engine):
    from mathutrice import migrations
    from mathutrice.database import get_session

    migrations.upgrade(engine)

    def session_of_this_test():
        with Session(engine) as session:
            yield session

    app.app.dependency_overrides[get_session] = session_of_this_test
    with Session(engine) as session:
        yield session
    del app.app.dependency_overrides[get_session]


@pytest.fixture
def browser(app, db, monkeypatch):
    from mathutrice import settings
    from mathutrice.templating import templates

    monkeypatch.setattr(settings, "DEV_LOGIN_KEY", None)
    monkeypatch.setitem(templates.env.globals, "dev_login_key_set", False)
    return TestClient(app.app, follow_redirects=False)


@pytest.fixture
def llm(app, monkeypatch):
    from mathutrice.llm_client import client

    received = []

    def create(messages, stream=False, **options):
        received.append(messages)
        part = SimpleNamespace(content="réponse")
        answer = SimpleNamespace(choices=[SimpleNamespace(delta=part, message=part)])
        return (part for part in [answer]) if stream else answer

    monkeypatch.setattr(client.chat.completions, "create", create)
    return received


@pytest.fixture
def seeded(db):
    from mathutrice.seed import seed_missing

    seed_missing(db.get_bind(), demo_accounts=False)


@pytest.fixture
def llm_stub(app, monkeypatch):
    from llm_stub import LLMStub
    from mathutrice.llm_client import client

    with LLMStub() as stub:
        monkeypatch.setattr(client, "base_url", stub.url)
        yield stub


@pytest.fixture
def sign_in(app, seeded, llm_stub, monkeypatch):
    from mathutrice import settings

    monkeypatch.setattr(settings, "DEV_LOGIN_KEY", None)
    config = uvicorn.Config(
        app.app, port=0, lifespan="off", log_config=None, timeout_graceful_shutdown=2
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    browsers = []

    def signed_in(email):
        browser = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=30)
        browser.post("/dev/login", data={"email": email})
        browsers.append(browser)
        return browser

    yield signed_in
    llm_stub.released.set()
    for browser in browsers:
        browser.close()
    server.should_exit = True
    thread.join()
