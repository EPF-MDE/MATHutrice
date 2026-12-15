import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

PROBE = """
import json
from unittest import mock
from urllib.parse import parse_qs, urlencode, urlsplit
import msal
from fastapi.testclient import TestClient

SCRIPT = "<script>alert(1)</script>"
CLAIMS = {"email": "eleve@epfedu.fr", "name": "Eleve"}
token_requests = []
answer = {}


class FakeMsal:
    def __init__(self, *args, **kwargs):
        pass

    def get_authorization_request_url(self, scopes, redirect_uri, state):
        return "https://entra.invalid/?" + urlencode({"state": state})

    def acquire_token_by_authorization_code(self, code, **kwargs):
        token_requests.append(code)
        return answer


msal.ConfidentialClientApplication = FakeMsal

from mathutrice import app

app.create_db_and_tables()


def visitor():
    return TestClient(app.app, base_url="https://testserver", follow_redirects=False)


def start(browser):
    location = browser.get("/test_login").headers["location"]
    return parse_qs(urlsplit(location).query)["state"][0]


def callback(browser, entra=None, **query):
    token_requests.clear()
    answer.clear()
    answer.update(entra or {"id_token_claims": CLAIMS})
    response = browser.get("/auth", params=query)
    return {
        "status": response.status_code,
        "page": response.text,
        "token_requests": len(token_requests),
        "signed_in": browser.get("/").status_code == 200,
    }


seen = {}
browser = visitor()
state = start(browser)
seen["right"] = callback(browser, code="c", state=state)
browser.cookies.clear()
seen["never started"] = callback(browser, code="c", state=state)
seen["nothing at all"] = callback(visitor(), code="c")

browser = visitor()
start(browser)
seen["missing"] = callback(browser, code="c")

browser = visitor()
start(browser)
seen["empty"] = callback(browser, code="c", state="")

browser = visitor()
state = start(browser)
seen["wrong"] = callback(browser, code="c", state="é" + state)
seen["right after a wrong one"] = callback(browser, code="c", state=state)

browser = visitor()
state = start(browser)
refusal = {"error": "invalid_grant", "error_description": SCRIPT}
seen["token error"] = callback(browser, refusal, code="c", state=state)
seen["reused"] = callback(browser, code="c", state=state)

browser = visitor()
state = start(browser)
seen["entra error"] = callback(browser, error=SCRIPT, state=state)
seen["error without a state"] = callback(visitor(), error=SCRIPT)

browser = visitor()
seen["states"] = [start(browser), start(browser)]
print("PROBE " + json.dumps(seen))
"""


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    database = tmp_path_factory.mktemp("entra") / "test.db"
    done = subprocess.run(
        [sys.executable, "-c", PROBE],
        cwd=ROOT,
        env={
            "PATH": os.environ["PATH"],
            "PYTHONIOENCODING": "utf-8",
            "PYTHON_DOTENV_DISABLED": "1",
            "SESSION_SECRET": "test-session-secret",
            "DATABASE_URL": f"sqlite:///{database}",
            "LLM_BASE_URL": "http://llm.invalid/v1",
            "LLM_API_KEY": "k",
            "LLM_MODEL": "m",
            "AUTH_MODE": "entra",
            "CLIENT_ID": "c",
            "CLIENT_SECRET": "s",
            "TENANT_ID": "t",
            "REDIRECT_URL": "https://mathutrice.invalid/auth",
            "POST_LOGOUT_REDIRECT_URL": "https://mathutrice.invalid/test_login",
        },
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return done


@pytest.fixture(scope="module")
def seen(run):
    line = next(x for x in run.stdout.splitlines() if x.startswith("PROBE "))
    return json.loads(line.removeprefix("PROBE "))


def outcome(result):
    return result["status"], result["token_requests"], result["signed_in"]


def test_the_state_of_this_sign_in_is_accepted(seen):
    assert outcome(seen["right"]) == (302, 1, True)


@pytest.mark.parametrize(
    "name",
    [
        "missing",
        "empty",
        "wrong",
        "reused",
        "right after a wrong one",
        "never started",
        "nothing at all",
        "error without a state",
    ],
)
def test_any_other_state_is_refused_without_calling_entra(seen, name):
    assert outcome(seen[name]) == (400, 0, False)
    assert 'href="/test_login"' in seen[name]["page"]


@pytest.mark.parametrize(
    "name, token_requests", [("entra error", 0), ("token error", 1)]
)
def test_an_error_from_entra_is_shown_as_text(seen, name, token_requests):
    assert outcome(seen[name]) == (400, token_requests, False)
    assert "<script>" not in seen[name]["page"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in seen[name]["page"]


def test_the_state_is_not_printed(run, seen):
    logs = [x for x in run.stdout.splitlines() if not x.startswith("PROBE ")]

    for state in seen["states"]:
        assert state not in "\n".join(logs)
