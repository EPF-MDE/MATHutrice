import os
import re
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url
from sqlmodel import create_engine, text

from conftest import TEST_SETTINGS

ROOT = Path(__file__).resolve().parent.parent
REAL_COURSES = ROOT / "docs" / "ft-math-courses"


def test_health_says_signed_out_that_rag_is_off(app):
    answer = TestClient(app.app).get("/health")

    assert (answer.status_code, answer.json()) == (200, {"rag": "off"})


def test_health_says_signed_out_how_many_passages_are_indexed(app, rag_on):
    rag_on()

    answer = TestClient(app.app).get("/health")

    assert (answer.status_code, answer.json()) == (200, {"rag": "on", "passages": 7})


def start(code="from mathutrice import app", **settings):
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env={"PATH": os.environ["PATH"], "PYTHONIOENCODING": "utf-8"}
        | TEST_SETTINGS
        | settings,
        capture_output=True,
        text=True,
        timeout=120,
    )


ONNXRUNTIME_WARNING = re.compile(
    r"(\x1b\[[\d;]+m)?\d{4}-\d\d-\d\d [\d:.]+ \[W:onnxruntime:"
)


def assert_refused(run, *causes):
    assert run.returncode == 1, run.stderr
    assert "Traceback" not in run.stderr
    written_by_the_application = [
        line for line in run.stderr.splitlines() if not ONNXRUNTIME_WARNING.match(line)
    ]
    assert len(written_by_the_application) == 1, run.stderr
    for cause in causes:
        assert cause in written_by_the_application[0]


POSTGRES = "postgresql+psycopg2://u:secret@db.invalid/d"


def test_refuses_a_value_of_rag_that_is_neither_on_nor_off():
    assert_refused(start(RAG="yes", DATABASE_URL=POSTGRES), "RAG invalid: 'yes'")


def test_refuses_rag_without_the_folder_of_the_model():
    assert_refused(start(RAG="on", DATABASE_URL=POSTGRES), "RAG_MODEL_DIR missing")


def test_refuses_rag_on_a_database_other_than_postgresql(tmp_path):
    run = start(RAG="on", RAG_MODEL_DIR="m", DATABASE_URL=f"sqlite:///{tmp_path}/t.db")

    assert_refused(run, "RAG", "PostgreSQL", "DATABASE_URL")


def test_refuses_rag_without_its_libraries():
    code = "import sys; sys.modules['fastembed'] = None; from mathutrice import app"

    run = start(code, RAG="on", RAG_MODEL_DIR="m", DATABASE_URL=POSTGRES)

    assert_refused(run, "fastembed missing", "uv sync --extra rag")


@pytest.fixture
def start_on_this_index(vectors, engine, tmp_path):
    pytest.importorskip("fastembed")
    with engine.connect() as connection:
        schema = connection.execute(text("SELECT current_schema()")).scalar_one()
    url = make_url(os.environ["TEST_POSTGRES_URL"]).update_query_dict(
        {"options": f"-csearch_path={schema},public"}
    )
    return lambda: start(
        RAG="on",
        RAG_MODEL_DIR=str(tmp_path / "no-model"),
        DATABASE_URL=url.render_as_string(hide_password=False),
    )


def test_refuses_rag_without_an_index(start_on_this_index):
    assert_refused(start_on_this_index(), "index", "python -m mathutrice.rag.index")


def test_refuses_rag_with_an_empty_index(rag_on, engine, start_on_this_index):
    rag_on()
    with engine.begin() as connection:
        connection.execute(text("DELETE FROM course_passage"))

    assert_refused(
        start_on_this_index(), "index", "empty", "python -m mathutrice.rag.index"
    )


def test_refuses_an_index_built_with_another_model(rag_on, engine, start_on_this_index):
    rag_on()
    with engine.begin() as connection:
        connection.execute(text("UPDATE course_passage SET model = 'another'"))

    assert_refused(start_on_this_index(), "another model", "mathutrice.rag.index")


def test_refuses_rag_without_the_files_of_the_model(rag_on, start_on_this_index):
    rag_on()

    assert_refused(start_on_this_index(), "model", "missing from RAG_MODEL_DIR")


@pytest.fixture
def engine_without_rights(vectors):
    name = f"test_{uuid4().hex}"
    url = make_url(os.environ["TEST_POSTGRES_URL"])
    server = create_engine(url, isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text(f"CREATE DATABASE {name}"))
        connection.execute(text(f"CREATE ROLE {name}"))
    engine = create_engine(
        url.set(database=name), connect_args={"options": f"-crole={name}"}
    )
    yield engine
    engine.dispose()
    with server.connect() as connection:
        connection.execute(text(f"DROP DATABASE {name}"))
        connection.execute(text(f"DROP ROLE {name}"))
    server.dispose()


def test_the_command_says_who_creates_the_extension(
    app, engine_without_rights, embed, courses
):
    pytest.importorskip("pypdf")
    from mathutrice.rag.index import rebuild

    with pytest.raises(SystemExit, match="administrator.*CREATE EXTENSION vector"):
        rebuild(courses(), engine_without_rights, embed)


def test_the_command_and_the_start_use_the_real_model(
    app, vectors, engine, monkeypatch, capsys
):
    folder = os.environ.get("RAG_MODEL_DIR")
    if not folder:
        pytest.skip("RAG_MODEL_DIR is not set")
    from mathutrice import rag, settings
    from mathutrice.rag import index

    monkeypatch.setattr(settings, "RAG_MODEL_DIR", folder)
    monkeypatch.setattr(index, "application_engine", engine)

    index.main([str(REAL_COURSES)])
    rag.start(engine)
    status = rag.status()
    rag.stop()

    with engine.connect() as connection:
        sizes = connection.execute(
            text("SELECT DISTINCT vector_dims(embedding) FROM course_passage")
        ).scalars()
        assert list(sizes) == [384]
    report = capsys.readouterr().out
    assert report.count(" passages\n") == 7
    assert f"{status['passages']} passages indexed" in report
