"""What the application does at startup with its settings: which ones it refuses
to start without, and what AUTH_MODE opens.

mathutrice.app reads its settings at import time, so each test starts it in a
process of its own, on a database of its own.

Run with: uv run python -m unittest discover tests
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

LLM_SETTINGS = {
    "LLM_BASE_URL": "http://llm.invalid/v1",
    "LLM_API_KEY": "k",
    "LLM_MODEL": "m",
}
ENTRA_SETTINGS = {
    "CLIENT_ID": "c",
    "CLIENT_SECRET": "s",
    "TENANT_ID": "t",
    "REDIRECT_URL": "https://mathutrice.invalid/auth",
    "POST_LOGOUT_REDIRECT_URL": "https://mathutrice.invalid/test_login",
}

# Starts the application, lifespan included, then prints what it answers and
# what its database holds.
PROBE = """
import json
from fastapi.testclient import TestClient
from sqlmodel import Session, select
from mathutrice import app, models

with TestClient(app.app, follow_redirects=False) as browser:
    get = browser.get("/dev/login").status_code
    post = browser.post("/dev/login", data={"email": "eleve@epfedu.fr"}).status_code

with Session(app.engine) as session:
    emails = sorted(session.exec(select(models.User.email)).all())
    notions = len(session.exec(select(models.Notion)).all())

print("PROBE " + json.dumps(
    {"get": get, "post": post, "emails": emails, "notions": notions}
))
"""


def _start(settings):
    """Runs the probe with these settings only, whatever .env or the shell say."""
    with tempfile.TemporaryDirectory() as directory:
        return subprocess.run(
            [sys.executable, "-c", PROBE],
            cwd=ROOT,
            env={
                "PATH": os.environ["PATH"],
                "PYTHONIOENCODING": "utf-8",
                "PYTHON_DOTENV_DISABLED": "1",
                "SESSION_SECRET": "test-session-secret",
                "DATABASE_URL": f"sqlite:///{directory}/mathutrice.db",
                **settings,
            },
            capture_output=True,
            text=True,
            timeout=120,
        )


class StartupSettings(unittest.TestCase):
    def probe(self, settings):
        run = _start(settings)
        self.assertEqual(run.returncode, 0, run.stderr)
        line = next(x for x in run.stdout.splitlines() if x.startswith("PROBE "))
        return json.loads(line.removeprefix("PROBE "))

    def test_auth_mode_unset_means_entra_with_no_dev_login(self):
        seen = self.probe(LLM_SETTINGS | ENTRA_SETTINGS)

        self.assertEqual((seen["get"], seen["post"]), (404, 404))

    def test_auth_mode_unset_refuses_to_start_without_the_entra_settings(self):
        for name in ENTRA_SETTINGS:
            with self.subTest(name):
                run = _start(LLM_SETTINGS | ENTRA_SETTINGS | {name: ""})

                self.assertNotEqual(run.returncode, 0)
                self.assertIn(f"ValueError: {name} missing", run.stderr)

    def test_entra_creates_the_reference_data_and_no_demo_account(self):
        for auth_mode in ({}, {"AUTH_MODE": "entra"}):
            with self.subTest(auth_mode):
                seen = self.probe(LLM_SETTINGS | ENTRA_SETTINGS | auth_mode)

                self.assertEqual(seen["emails"], [])
                self.assertEqual(seen["notions"], 7)

    def test_dev_creates_one_demo_account_per_role_and_serves_the_dev_login(self):
        seen = self.probe(LLM_SETTINGS | {"AUTH_MODE": "dev"})

        self.assertEqual(
            seen["emails"], ["admin@epf.fr", "eleve@epfedu.fr", "enseignant@epf.fr"]
        )
        self.assertEqual((seen["get"], seen["post"]), (200, 303))

    def test_refuses_to_start_without_each_llm_setting(self):
        for name in LLM_SETTINGS:
            for value in (None, ""):
                with self.subTest(name, value=value):
                    settings = LLM_SETTINGS | {"AUTH_MODE": "dev", name: value}
                    run = _start({k: v for k, v in settings.items() if v is not None})

                    self.assertNotEqual(run.returncode, 0)
                    self.assertIn(f"ValueError: {name} missing", run.stderr)


if __name__ == "__main__":
    unittest.main()
