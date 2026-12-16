import math
import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

load_dotenv()


def _stripped(name):
    return (os.getenv(name) or "").strip()


def _require(**values):
    missing = [name for name, value in values.items() if not value]

    if missing:
        sys.exit(f"{', '.join(missing)} missing")


def _positive(name, default, number=float):
    raw = _stripped(name)

    if not raw:
        return default

    try:
        value = number(raw)
    except ValueError:
        value = 0

    if not 0 < value < math.inf:
        sys.exit(f"{name} invalid: {raw!r} (expected a positive number)")

    return value


DATABASE_URL = os.getenv("DATABASE_URL")
_require(DATABASE_URL=DATABASE_URL)

try:
    make_url(DATABASE_URL).get_dialect()
except (ArgumentError, ValueError):
    sys.exit("DATABASE_URL invalid (expected an SQLAlchemy URL)")

UPLOAD_DIR = _stripped("UPLOAD_DIR") or str(
    Path(__file__).resolve().parent.parent / "rag_documents"
)

SESSION_SECRET = os.getenv("SESSION_SECRET")
_require(SESSION_SECRET=SESSION_SECRET)

AUTH_MODE = (os.getenv("AUTH_MODE") or "entra").strip().lower()

if AUTH_MODE not in ("entra", "dev"):
    sys.exit(
        f"AUTH_MODE invalid: {os.getenv('AUTH_MODE')!r} (expected 'entra' or 'dev')"
    )

DEV_LOGIN_KEY = _stripped("DEV_LOGIN_KEY") or None

LLM_BASE_URL = os.getenv("LLM_BASE_URL")
LLM_API_KEY = os.getenv("LLM_API_KEY")
LLM_MODEL = os.getenv("LLM_MODEL")
_require(LLM_BASE_URL=LLM_BASE_URL, LLM_API_KEY=LLM_API_KEY, LLM_MODEL=LLM_MODEL)

LLM_MAX_PARALLEL_CALLS = _positive("LLM_MAX_PARALLEL_CALLS", 16, int)
LLM_CALL_TIMEOUT = _positive("LLM_CALL_TIMEOUT", 60)
LLM_REQUEST_DEADLINE = _positive("LLM_REQUEST_DEADLINE", 270)

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")
TENANT_ID = os.getenv("TENANT_ID")
REDIRECT_URL = os.getenv("REDIRECT_URL")
POST_LOGOUT_REDIRECT_URL = os.getenv("POST_LOGOUT_REDIRECT_URL")

if AUTH_MODE == "entra":
    _require(CLIENT_ID=CLIENT_ID)
    _require(CLIENT_SECRET=CLIENT_SECRET)
    _require(TENANT_ID=TENANT_ID)
    _require(REDIRECT_URL=REDIRECT_URL)
    _require(POST_LOGOUT_REDIRECT_URL=POST_LOGOUT_REDIRECT_URL)

POSTHOG_PROJECT_TOKEN = _stripped("POSTHOG_PROJECT_TOKEN")
POSTHOG_HOST = _stripped("POSTHOG_HOST").rstrip("/")
POSTHOG_ENVIRONMENT = _stripped("POSTHOG_ENVIRONMENT")

if POSTHOG_PROJECT_TOKEN:
    _require(POSTHOG_HOST=POSTHOG_HOST)
    _require(POSTHOG_ENVIRONMENT=POSTHOG_ENVIRONMENT)

_rag = _stripped("RAG").lower() or "off"

if _rag not in ("on", "off"):
    sys.exit(f"RAG invalid: {os.getenv('RAG')!r} (expected 'on' or 'off')")

RAG = _rag == "on"
RAG_MODEL_DIR = _stripped("RAG_MODEL_DIR") or None

if RAG:
    if make_url(DATABASE_URL).get_backend_name() != "postgresql":
        sys.exit("RAG=on needs PostgreSQL: see DATABASE_URL")

    _require(RAG_MODEL_DIR=RAG_MODEL_DIR)
