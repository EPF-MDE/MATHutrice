from fastapi import FastAPI, Request, Depends
from fastapi.responses import (
    HTMLResponse,
    RedirectResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware
from pydantic import BaseModel
from contextlib import asynccontextmanager
from sqlmodel import SQLModel, select
from mathutrice.database import engine, get_session, Session
from apscheduler.schedulers.background import BackgroundScheduler
from mathutrice import models, production_signals, settings
from mathutrice.auth import get_current_user, router as auth_router
from mathutrice.conversations import router as conversations_router
from mathutrice.conversations.cleanup import cleanup_old_conversations
from mathutrice.seed import seed_missing
from mathutrice.sessions import router as sessions_router
from mathutrice.templating import templates
from mathutrice.uploads import router as uploads_router
import posthog
from posthog import Posthog
from opentelemetry.sdk._logs import (
    LoggerProvider,
    LoggingHandler,
    LogRecordProcessor,
)
from opentelemetry.sdk._logs.export import BatchLogRecordProcessor
from opentelemetry.exporter.otlp.proto.http._log_exporter import OTLPLogExporter
from opentelemetry.sdk.resources import Resource
import uvicorn
import os
import re
import logging
import uuid


# ------------------------------------------------------------------
# Database
# ------------------------------------------------------------------


def create_db_and_tables():
    SQLModel.metadata.create_all(engine)


# ------------------------------------------------------------------
# Production signals — PostHog, off unless POSTHOG_PROJECT_TOKEN is set
# ------------------------------------------------------------------

# Only the application's own records are exported. HTTP libraries log every
# request with its full URL, and some LLM endpoints carry a secret in their URL
# path; a list of their logger names missed httpx2 once, so third-party records
# stay local, whatever their logger. uvicorn's access log is exported too, on
# a handler of its own: one line per request, the method and path it answered
# and its status, from which a route's requests are counted.
_is_exportable = logging.Filter("mathutrice")
ACCESS_LOGGER = "uvicorn.access"

# Entra sends the user back to /auth?code=…&state=…, and uvicorn logs that line
# like any other. A query string ends at the first whitespace.
_QUERY_STRING = re.compile(r"\?\S+")


def _without_query_strings(value):
    """The value of a log's body or attribute, its URLs cut at the "?"."""
    if value is None or isinstance(value, (bool, int, float)):
        return value

    if isinstance(value, dict):
        return {k: _without_query_strings(v) for k, v in value.items()}

    if isinstance(value, (list, tuple)):
        return [_without_query_strings(v) for v in value]

    return _QUERY_STRING.sub("?[redacted]", str(value))


class _QueryStringRedactor(LogRecordProcessor):
    """Redacts every exported record, whichever logger and handler carry it.

    It sits on the provider, ahead of the exporter, so a handler added later
    is covered too. The lines the host keeps locally are unchanged.
    """

    def on_emit(self, log_record):
        record = log_record.log_record
        record.body = _without_query_strings(record.body)
        record.attributes = _without_query_strings(dict(record.attributes or {}))

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis=30000):
        return True


def start_production_signals():
    """Starts PostHog error tracking and log forwarding.

    Returns the PostHog client and the log provider, or (None, None) when
    POSTHOG_PROJECT_TOKEN is unset.
    """
    token = settings.POSTHOG_PROJECT_TOKEN

    if not token:
        return None, None

    host = settings.POSTHOG_HOST
    environment = settings.POSTHOG_ENVIRONMENT

    client = Posthog(
        token,
        host=host,
        enable_exception_autocapture=True,
        super_properties={"environment": environment},
    )

    provider = LoggerProvider(
        resource=Resource.create(
            {
                "service.name": "mathutrice",
                "deployment.environment": environment,
            }
        )
    )
    # Processors run in the order they are added: redact, then export.
    provider.add_log_record_processor(_QueryStringRedactor())
    provider.add_log_record_processor(
        BatchLogRecordProcessor(
            OTLPLogExporter(
                endpoint=f"{host}/i/v1/logs",
                headers={"Authorization": f"Bearer {token}"},
            )
        )
    )
    handler = LoggingHandler(logger_provider=provider)
    handler.addFilter(_is_exportable)
    logging.getLogger().addHandler(handler)

    # uvicorn's own logging setup stops its access records at that logger, so
    # the root's handler never sees them. Where they do propagate, the root's
    # filter turns them away, and each is exported once.
    logging.getLogger(ACCESS_LOGGER).addHandler(
        LoggingHandler(logger_provider=provider)
    )

    return client, provider


@asynccontextmanager
async def lifespan(app: FastAPI):
    production_signals.posthog_client, log_provider = start_production_signals()

    create_db_and_tables()
    seed_missing(engine, demo_accounts=settings.AUTH_MODE == "dev")

    scheduler = BackgroundScheduler()
    scheduler.add_job(cleanup_old_conversations, "interval", hours=1)
    scheduler.start()

    yield

    scheduler.shutdown()

    if production_signals.posthog_client:
        production_signals.posthog_client.shutdown()

    if log_provider:
        log_provider.shutdown()


# ------------------------------------------------------------------
# FastAPI app
# ------------------------------------------------------------------


app = FastAPI(lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

if settings.AUTH_MODE == "dev":
    key_status = "défini" if settings.DEV_LOGIN_KEY else "non défini"
    print(
        "WARNING: AUTH_MODE=dev, connexion de développement active "
        "(aucune authentification, ne jamais utiliser en production), "
        f"DEV_LOGIN_KEY {key_status}"
    )
elif settings.DEV_LOGIN_KEY:
    print("WARNING: DEV_LOGIN_KEY défini mais ignoré (AUTH_MODE=entra)")


# Added before SessionMiddleware, so it runs inside it and reads the session.
# An exception leaving the context is captured, then raised again.
@app.middleware("http")
async def posthog_context(request: Request, call_next):
    if not production_signals.posthog_client:
        return await call_next(request)

    with posthog.new_context(client=production_signals.posthog_client):
        user = request.session.get("user")

        if user and user.get("email"):
            posthog.identify_context(user["email"])

        return await call_next(request)


# A session ends after 6 hours without a request, as EPF's IT manager set it:
# the cookie is signed again on every response, so the limit counts from the
# last request, not from the sign-in.
SESSION_IDLE_SECONDS = 6 * 3600

app.add_middleware(
        SessionMiddleware,
        secret_key=settings.SESSION_SECRET,
        https_only=settings.AUTH_MODE != "dev",
        same_site="lax",
        max_age=SESSION_IDLE_SECONDS,
)


# ------------------------------------------------------------------
# Paths
# ------------------------------------------------------------------


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app.mount(
    "/static",
    StaticFiles(directory=os.path.join(BASE_DIR, "static")),
    name="static",
)


app.include_router(auth_router)
app.include_router(sessions_router)
app.include_router(conversations_router)
app.include_router(uploads_router)


# ------------------------------------------------------------------
# TEACHER PAGE
# ------------------------------------------------------------------


@app.get("/teacher", response_class=HTMLResponse)
async def teacher_page(request: Request):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/test_login")

    if user.get("role") not in ("Teacher", "Admin"):
        return RedirectResponse("/")

    return templates.TemplateResponse(
        "upload.html",
        {"request": request},
    )


# ------------------------------------------------------------------
# HOME
# ------------------------------------------------------------------


@app.get("/", response_class=HTMLResponse)
async def home_page(
    request: Request,
    session: Session = Depends(get_session),
):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/test_login")

    if user.get("role") == "Teacher":
        return RedirectResponse("/teacher")

    notions = session.exec(select(models.Notion.notion_id, models.Notion.title)).all()

    return templates.TemplateResponse(
        "home.html",
        {
            "request": request,
            "notions": notions,
            "name": user.get("name").split(" ")[0],
        },
    )


# ------------------------------------------------------------------
# MODULE PAGE
# ------------------------------------------------------------------

@app.get("/module", response_class=HTMLResponse)
async def module_page(
    request: Request,
    id: str,
    session: Session = Depends(get_session),
):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/test_login")

    if user.get("role") == "Teacher":
        return RedirectResponse("/teacher")

    try:
        notion_uuid = uuid.UUID(id)
    except ValueError:
        return HTMLResponse(
            "<h2>Identifiant de module invalide</h2>",
            status_code=400,
        )

    notion = session.exec(
        select(models.Notion).where(models.Notion.notion_id == notion_uuid)
    ).first()

    if not notion:
        return HTMLResponse(
            "<h2>Module introuvable</h2>",
            status_code=404,
        )

    return templates.TemplateResponse(
        "module.html",
        {
            "request": request,
            "notion": notion,
            "module_id": str(notion.notion_id),
            "notion_key": notion.referentiel_key,
        },
    )

# ------------------------------------------------------------------
# QCM PAGE
# ------------------------------------------------------------------


@app.get("/qcm", response_class=HTMLResponse)
async def qcm_page(request: Request):
    user = get_current_user(request)

    if not user:
        return RedirectResponse("/test_login")

    if user.get("role") == "Teacher":
        return RedirectResponse("/teacher")

    return templates.TemplateResponse(
        "qcm.html",
        {"request": request},
    )


# ------------------------------------------------------------------
# Pydantic models
# ------------------------------------------------------------------


class QCMRequest(BaseModel):
    notion: str = "trigonométrie"
    niveau: str = "intermédiaire"
    n: int = 9


# ------------------------------------------------------------------
# Run app
# ------------------------------------------------------------------


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
    )