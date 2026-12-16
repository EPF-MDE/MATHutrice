import os
import sys
import tempfile
import threading
import time
import zlib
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
        url, connect_args={"options": f"-csearch_path={schema},public"}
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


@pytest.fixture
def vectors(engine):
    if engine.dialect.name != "postgresql":
        pytest.skip("TEST_POSTGRES_URL is not set")

    with engine.begin() as connection:
        connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector SCHEMA public"))


@pytest.fixture
def embed():
    def hashed_words(texts):
        return [
            [
                float(sum(zlib.crc32(word.encode()) % 384 == i for word in t.split()))
                or 0.001
                for i in range(384)
            ]
            for t in texts
        ]

    return hashed_words


def pdf_of(sentences):
    shown = " T* ".join(f"({sentence}) Tj" for sentence in sentences)
    content = f"BT /F1 12 Tf 14 TL 50 800 Td {shown} ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R"
        " /Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    file, offsets = "%PDF-1.4\n", []
    for number, body in enumerate(objects, 1):
        offsets.append(len(file))
        file += f"{number} 0 obj\n{body}\nendobj\n"
    table = "".join(f"{offset:010} 00000 n \n" for offset in offsets)
    return (
        f"{file}xref\n0 6\n0000000000 65535 f \n{table}"
        f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{len(file)}\n%%EOF\n"
    ).encode("ascii")


COURSE_FOLDERS = {
    "Analyse dimensionnelle": "analyse_dimensionnelle",
    "Fraction - Puissance - Radicaux": "fractions_puissances_radicaux",
    "Logarithme et exponentielle": "logarithme_exponentielle",
    "Manipulation d'expression litterale": "manipulation_expressions_litterales",
    "Résolution d'équations et d'inéquations": "equations_inequations",
    "Polynômes + Factorisation": "polynomes_factorisation",
    "Trigonométrie": "trigonometrie",
}


@pytest.fixture
def courses(tmp_path):
    root = tmp_path / "courses"

    def written(**sentences_of_notions):
        for name, notion in COURSE_FOLDERS.items():
            (root / name).mkdir(parents=True, exist_ok=True)
            sentences = sentences_of_notions.get(notion, [f"Cours {notion}"])
            (root / name / "cours.pdf").write_bytes(pdf_of(sentences))
        return root

    written.folders = COURSE_FOLDERS
    return written


@pytest.fixture
def rag_on(app, vectors, engine, embed, courses):
    pytest.importorskip("pypdf")
    from mathutrice import rag
    from mathutrice.rag.index import rebuild

    def on(**sentences_of_notions):
        rebuild(courses(**sentences_of_notions), engine, embed)
        rag.start(engine, embed=embed)

    yield on
    rag.stop()
