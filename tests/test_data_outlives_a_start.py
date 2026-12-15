import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.conftest import TEST_SETTINGS

ROOT = Path(__file__).resolve().parent.parent
PDF = b"%PDF-1.4 cours de trigonometrie"

ONE_START = """
import json
import sys
from fastapi.testclient import TestClient
from mathutrice import app, settings

with TestClient(app.app, base_url="http://testserver") as browser:
    browser.post("/dev/login", data={"email": "enseignant@epf.fr", "role": "teacher"})
    if sys.argv[1:] == ["upload"]:
        pdf = ("cours.pdf", sys.stdin.buffer.read(), "application/pdf")
        browser.post("/upload/pdf", files={"files": pdf}).raise_for_status()
    files = browser.get("/upload/list").json()["files"]

print("SEEN " + json.dumps([settings.UPLOAD_DIR, [f["name"] for f in files]]))
"""


@pytest.fixture
def one_start(tmp_path):
    def run(*arguments, **settings):
        done = subprocess.run(
            [sys.executable, "-c", ONE_START, *arguments],
            cwd=ROOT,
            env={
                "PATH": os.environ["PATH"],
                **TEST_SETTINGS,
                "DATABASE_URL": f"sqlite:///{tmp_path}/mathutrice.db",
                **settings,
            },
            input=PDF,
            capture_output=True,
            timeout=120,
        )
        assert done.returncode == 0, done.stderr.decode()
        line = next(x for x in done.stdout.decode().splitlines() if x.startswith("SEEN "))
        return json.loads(line.removeprefix("SEEN "))

    return run


def test_an_uploaded_pdf_is_in_upload_dir_and_listed_after_a_new_start(
    one_start, tmp_path
):
    folder = tmp_path / "volume" / "pdf"

    one_start("upload", UPLOAD_DIR=str(folder))

    assert [file.read_bytes() for file in folder.iterdir()] == [PDF]
    assert one_start(UPLOAD_DIR=str(folder)) == [str(folder), ["cours.pdf"]]


@pytest.mark.parametrize("unset", [{}, {"UPLOAD_DIR": " "}])
def test_without_upload_dir_pdfs_stay_in_the_package_folder(one_start, unset):
    folder, _ = one_start(**unset)

    assert folder == str(ROOT / "mathutrice" / "rag_documents")
