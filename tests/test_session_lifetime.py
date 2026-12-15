"""A session ends after 6 hours without a request, in both sign-in modes; one
in use stays alive. EPF's IT manager set the 6 hours.

mathutrice.app reads AUTH_MODE at import time, so each mode runs in a process of
its own. The clock is time.time, which signs and checks the session cookie.

Run with: uv run pytest tests/test_session_lifetime.py
"""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

SETTINGS = {
    "dev": {"AUTH_MODE": "dev"},
    "entra": {
        "AUTH_MODE": "entra",
        "CLIENT_ID": "c",
        "CLIENT_SECRET": "s",
        "TENANT_ID": "t",
        "REDIRECT_URL": "https://mathutrice.invalid/auth",
        "POST_LOGOUT_REDIRECT_URL": "https://mathutrice.invalid/test_login",
    },
}

# Signs a Student in through a route of its own, the same way in both modes,
# then visits the home page as the clock moves, and prints what it saw.
PROBE = """
import json
import time
from unittest import mock
from fastapi import Request
from fastapi.testclient import TestClient
from mathutrice import app

app.create_db_and_tables()


@app.app.get("/probe/sign-in")
def probe_sign_in(request: Request):
    request.session["user"] = {
        "email": "eleve@epfedu.fr",
        "name": "Eleve",
        "role": "Student",
        "impersonate": False,
    }
    return {}


now = [1_800_000_000.0]
HOUR = 3600


def signed_in():
    browser = TestClient(app.app, base_url="https://testserver", follow_redirects=False)
    response = browser.get("/probe/sign-in")
    return browser, response.headers["set-cookie"]


def home_after(browser, hours):
    now[0] += hours * HOUR
    response = browser.get("/")
    return response.headers.get("location", response.status_code)


with mock.patch("time.time", lambda: now[0]):
    browser, cookie = signed_in()
    idle_5h59 = home_after(browser, 5 + 59 / 60)

    browser, _ = signed_in()
    idle_6h01 = home_after(browser, 6 + 1 / 60)

    browser, _ = signed_in()
    in_use = [home_after(browser, 5 + 59 / 60) for _ in range(3)]

print("PROBE " + json.dumps({
    "cookie": cookie,
    "idle_5h59": idle_5h59,
    "idle_6h01": idle_6h01,
    "in_use": in_use,
}))
"""


@pytest.fixture(scope="module", params=sorted(SETTINGS))
def seen(request):
    with tempfile.TemporaryDirectory() as directory:
        run = subprocess.run(
            [sys.executable, "-c", PROBE],
            cwd=ROOT,
            env={
                "PATH": os.environ["PATH"],
                "PYTHONIOENCODING": "utf-8",
                "PYTHON_DOTENV_DISABLED": "1",
                "SESSION_SECRET": "test-session-secret",
                "DATABASE_URL": f"sqlite:///{directory}/mathutrice.db",
                "LLM_BASE_URL": "http://llm.invalid/v1",
                "LLM_API_KEY": "k",
                "LLM_MODEL": "m",
                **SETTINGS[request.param],
            },
            capture_output=True,
            text=True,
            timeout=120,
        )
    assert run.returncode == 0, run.stderr
    line = next(x for x in run.stdout.splitlines() if x.startswith("PROBE "))
    return json.loads(line.removeprefix("PROBE "))


def test_the_session_cookie_lasts_6_hours(seen):
    assert "Max-Age=21600" in seen["cookie"]


def test_a_session_idle_for_less_than_6_hours_is_still_signed_in(seen):
    assert seen["idle_5h59"] == 200


def test_a_session_idle_for_more_than_6_hours_lands_on_the_sign_in_page(seen):
    assert seen["idle_6h01"] == "/test_login"


def test_a_session_in_use_outlives_6_hours(seen):
    assert seen["in_use"] == [200, 200, 200]
