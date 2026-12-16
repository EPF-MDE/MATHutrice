from fastapi import Depends, FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware
from contextlib import asynccontextmanager
from mathutrice.database import engine
from apscheduler.schedulers.background import BackgroundScheduler
from mathutrice import migrations, production_signals, rag, settings
from mathutrice.auth import router as auth_router
from mathutrice.conversations import router as conversations_router
from mathutrice.conversations.cleanup import cleanup_old_conversations
from mathutrice.llm_client import start_the_request_deadline
from mathutrice.pages import router as pages_router
from mathutrice.seed import seed_missing
from mathutrice.sessions import router as sessions_router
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


def create_db_and_tables():
    migrations.upgrade(engine)


_is_exportable = logging.Filter("mathutrice")
ACCESS_LOGGER = "uvicorn.access"

_QUERY_STRING = re.compile(r"\?\S+")


def _without_query_strings(value):
    if value is None or isinstance(value, (bool, int, float)):
        return value

    if isinstance(value, dict):
        return {k: _without_query_strings(v) for k, v in value.items()}

    if isinstance(value, (list, tuple)):
        return [_without_query_strings(v) for v in value]

    return _QUERY_STRING.sub("?[redacted]", str(value))


class _QueryStringRedactor(LogRecordProcessor):
    def on_emit(self, log_record):
        record = log_record.log_record
        record.body = _without_query_strings(record.body)
        record.attributes = _without_query_strings(dict(record.attributes or {}))

    def shutdown(self):
        pass

    def force_flush(self, timeout_millis=30000):
        return True


def start_production_signals():
    token = settings.POSTHOG_PROJECT_TOKEN

    if not token:
        return None, None

    host = settings.POSTHOG_HOST
    environment = settings.POSTHOG_ENVIRONMENT

    client = Posthog(
        token,
        host=host,
        enable_exception_autocapture=True,
        before_send=production_signals.without_quoted_texts,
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


if settings.RAG:
    rag.start(engine)


app = FastAPI(
    lifespan=lifespan, dependencies=[Depends(start_the_request_deadline)]
)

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


@app.middleware("http")
async def posthog_context(request: Request, call_next):
    if not production_signals.posthog_client:
        return await call_next(request)

    production_signals.start_a_request()

    with posthog.new_context(client=production_signals.posthog_client):
        user = request.session.get("user")

        if user and user.get("email"):
            posthog.identify_context(user["email"])

        return await call_next(request)


SESSION_IDLE_SECONDS = 6 * 3600

app.add_middleware(
        SessionMiddleware,
        secret_key=settings.SESSION_SECRET,
        https_only=settings.AUTH_MODE != "dev",
        same_site="lax",
        max_age=SESSION_IDLE_SECONDS,
)


BASE_DIR = os.path.dirname(os.path.abspath(__file__))

app.mount(
    "/static",
    StaticFiles(directory=os.path.join(BASE_DIR, "static")),
    name="static",
)


@app.get("/health")
def health():
    return rag.status()


app.include_router(auth_router)
app.include_router(sessions_router)
app.include_router(conversations_router)
app.include_router(uploads_router)
app.include_router(pages_router)


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
    )