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

POSTHOG_SETTINGS = {
    "POSTHOG_PROJECT_TOKEN": "phc_test",
    "POSTHOG_HOST": "http://posthog.invalid",
    "POSTHOG_ENVIRONMENT": "test",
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
    """Runs the probe with these settings only, whatever .env or the shell say.
    A setting whose value is None is left unset."""
    with tempfile.TemporaryDirectory() as directory:
        return subprocess.run(
            [sys.executable, "-c", PROBE],
            cwd=ROOT,
            env={
                "PATH": os.environ["PATH"],
                "PYTHONIOENCODING": "utf-8",
                "PYTHON_DOTENV_DISABLED": "1",
                **{
                    name: value
                    for name, value in {
                        "SESSION_SECRET": "test-session-secret",
                        "DATABASE_URL": f"sqlite:///{directory}/mathutrice.db",
                        **settings,
                    }.items()
                    if value is not None
                },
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

    def assert_refused(self, settings, line):
        run = _start(settings)

        self.assertEqual(run.returncode, 1)
        self.assertEqual(run.stderr, f"{line}\n")

    def assert_each_is_required(self, names, settings):
        for name in names:
            for value in (None, ""):
                with self.subTest(name, value=value):
                    self.assert_refused(settings | {name: value}, f"{name} missing")

    def test_refuses_to_start_without_a_session_secret_or_a_database(self):
        self.assert_each_is_required(
            ("SESSION_SECRET", "DATABASE_URL"), LLM_SETTINGS | {"AUTH_MODE": "dev"}
        )

    def test_refuses_an_invalid_database_url_without_printing_it(self):
        for value in ("secret", "secret://u:p@h/d", "postgresql://u:p@h:secret/d"):
            with self.subTest(value):
                self.assert_refused(
                    LLM_SETTINGS | {"AUTH_MODE": "dev", "DATABASE_URL": value},
                    "DATABASE_URL invalid (expected an SQLAlchemy URL)",
                )

    def test_refuses_an_unknown_auth_mode(self):
        self.assert_refused(
            LLM_SETTINGS | {"AUTH_MODE": "Both"},
            "AUTH_MODE invalid: 'Both' (expected 'entra' or 'dev')",
        )

    def test_refuses_to_start_without_the_other_posthog_settings_once_the_token_is_set(self):
        self.assert_each_is_required(
            ("POSTHOG_HOST", "POSTHOG_ENVIRONMENT"),
            LLM_SETTINGS | POSTHOG_SETTINGS | {"AUTH_MODE": "dev"},
        )

    def test_reports_the_first_missing_setting_in_a_fixed_order(self):
        missing = dict.fromkeys(
            ["SESSION_SECRET", "DATABASE_URL", *LLM_SETTINGS, *ENTRA_SETTINGS]
        ) | {"POSTHOG_PROJECT_TOKEN": "phc_test"}

        self.assert_refused(missing, "DATABASE_URL missing")
        missing["DATABASE_URL"] = "sqlite://"
        self.assert_refused(missing | {"AUTH_MODE": "Both"}, "SESSION_SECRET missing")
        missing["SESSION_SECRET"] = "s"
        self.assert_refused(missing, "LLM_BASE_URL, LLM_API_KEY, LLM_MODEL missing")
        missing |= LLM_SETTINGS
        for name, value in ENTRA_SETTINGS.items():
            self.assert_refused(missing, f"{name} missing")
            missing[name] = value
        self.assert_refused(missing, "POSTHOG_HOST missing")

    def test_auth_mode_unset_means_entra_with_no_dev_login(self):
        seen = self.probe(LLM_SETTINGS | ENTRA_SETTINGS)

        self.assertEqual((seen["get"], seen["post"]), (404, 404))

    def test_auth_mode_unset_refuses_to_start_without_the_entra_settings(self):
        self.assert_each_is_required(ENTRA_SETTINGS, LLM_SETTINGS | ENTRA_SETTINGS)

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
        self.assert_each_is_required(
            LLM_SETTINGS, LLM_SETTINGS | {"AUTH_MODE": "dev"}
        )


if __name__ == "__main__":
    unittest.main()
