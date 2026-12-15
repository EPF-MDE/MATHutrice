from fastapi import FastAPI, Request, Depends, UploadFile, File
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    StreamingResponse,
    RedirectResponse,
)
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.sessions import SessionMiddleware
from pydantic import BaseModel
from typing import List as TList, Optional
from contextlib import asynccontextmanager
from sqlmodel import SQLModel, select, delete, func
from mathutrice.database import engine, get_session, Session
from mathutrice.database import Session as DBSession
from apscheduler.schedulers.background import BackgroundScheduler
from mathutrice import models, production_signals, settings
from mathutrice.auth import get_current_user, router as auth_router
from mathutrice.production_signals import report_caught_exception
from mathutrice.seed import seed_missing
from mathutrice.sessions import router as sessions_router
from mathutrice.templating import templates
from mathutrice.fonctions_python.chatbot import (
    chat,
    chat_stream_with_history,
    reset_conversation,
)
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
import shutil
import os
import re
import logging
import uuid
from datetime import datetime, timedelta


# ------------------------------------------------------------------
# Database
# ------------------------------------------------------------------


def create_db_and_tables():
    SQLModel.metadata.create_all(engine)


# ------------------------------------------------------------------
# Cleanup — supprime conversations + messages de plus de 24h
# ------------------------------------------------------------------


# The cleanup job runs outside any request, so no user is signed in there. What
# it sends goes under this name: one "user", the job itself.
CLEANUP_JOB = "mathutrice-cleanup"


def cleanup_old_conversations():
    """The scheduler's job: deletes the old conversations, in a context of its own."""
    if not production_signals.posthog_client:
        return delete_old_conversations()

    with posthog.new_context(client=production_signals.posthog_client):
        posthog.identify_context(CLEANUP_JOB)
        delete_old_conversations()


def delete_old_conversations(now: Optional[datetime] = None):
    """Deletes each conversation in which nothing was said for 24 hours, with
    its messages. A conversation without a message counts from its start."""
    with DBSession(engine) as session:
        cutoff = (now or datetime.utcnow()) - timedelta(hours=24)

        last_message_at = (
            select(func.max(models.Message.sent_at))
            .where(
                models.Message.conversation_id == models.Conversation.conversation_id
            )
            .scalar_subquery()
        )
        old_conv_ids = session.exec(
            select(models.Conversation.conversation_id).where(
                func.coalesce(last_message_at, models.Conversation.started_at) < cutoff
            )
        ).all()

        for conv_id in old_conv_ids:
            session.exec(
                delete(models.Message).where(models.Message.conversation_id == conv_id)
            )
            session.exec(
                delete(models.Conversation).where(
                    models.Conversation.conversation_id == conv_id
                )
            )

        session.commit()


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

UPLOAD_DIR = os.path.join(BASE_DIR, "rag_documents")
os.makedirs(UPLOAD_DIR, exist_ok=True)


app.include_router(auth_router)
app.include_router(sessions_router)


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
# PDF Upload
# ------------------------------------------------------------------


@app.post("/upload/pdf")
async def upload_pdf(
    request: Request,
    files: TList[UploadFile] = File(...),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(
            status_code=401,
            content={"detail": "Non connecté"},
        )

    if user.get("role") not in ("Teacher", "Admin"):
        return JSONResponse(
            status_code=403,
            content={"detail": "Accès refusé"},
        )

    email_prefix = user["email"].replace("@", "_at_")

    saved = []

    for file in files:
        if file.content_type != "application/pdf":
            continue

        filename = f"{email_prefix}__{file.filename}"
        dest = os.path.join(UPLOAD_DIR, filename)

        with open(dest, "wb") as f:
            shutil.copyfileobj(file.file, f)

        saved.append(file.filename)

    return {
        "ok": True,
        "message": f"{len(saved)} fichier(s) uploadé(s).",
        "files": saved,
    }


# ------------------------------------------------------------------
# PDF List
# ------------------------------------------------------------------


@app.get("/upload/list")
async def list_pdfs(request: Request):
    user = get_current_user(request)

    if not user:
        return JSONResponse(
            status_code=401,
            content={"detail": "Non connecté"},
        )

    if user.get("role") not in ("Teacher", "Admin"):
        return JSONResponse(
            status_code=403,
            content={"detail": "Accès refusé"},
        )

    email_prefix = user["email"].replace("@", "_at_")

    files = []

    for filename in os.listdir(UPLOAD_DIR):
        if not filename.endswith(".pdf"):
            continue

        if user.get("role") == "Teacher" and not filename.startswith(email_prefix):
            continue

        path = os.path.join(UPLOAD_DIR, filename)
        stat = os.stat(path)

        parts = filename.split("__", 1)

        display_name = parts[1] if len(parts) == 2 else filename
        uploader = parts[0].replace("_at_", "@") if len(parts) == 2 else "unknown"

        files.append(
            {
                "name": display_name,
                "uploader": uploader,
                "size": f"{stat.st_size / (1024 * 1024):.1f} MB",
                "date": datetime.fromtimestamp(stat.st_mtime).strftime(
                    "%d/%m/%Y %H:%M"
                ),
            }
        )

    files.sort(
        key=lambda x: x["date"],
        reverse=True,
    )

    return {
        "ok": True,
        "files": files,
    }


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
# CHAT PAGE
# ------------------------------------------------------------------


@app.get("/chat", response_class=HTMLResponse)
async def chat_page(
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
        "chat.html",
        {
            "request": request,
            "notions": notions,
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


class ChatRequest(BaseModel):
    message: str
    conversation_id: Optional[str] = None


# ------------------------------------------------------------------
# CONVERSATIONS — liste les conversations de l'utilisateur
# ------------------------------------------------------------------


@app.get("/conversations")
async def list_conversations(
    request: Request,
    session: Session = Depends(get_session),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
        select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    conversations = session.exec(
        select(models.Conversation)
        .where(models.Conversation.sso_id == sso_id)
        .order_by(models.Conversation.updated_at.desc())
    ).all()

    return {
        "ok": True,
        "conversations": [
            {
                "id": str(c.conversation_id),
                "title": c.title,
                "updated_at": c.updated_at.isoformat(),
                "started_at": c.started_at.isoformat(),
            }
            for c in conversations
        ],
    }


# ------------------------------------------------------------------
# CONVERSATIONS — charge une conversation complète
# ------------------------------------------------------------------


@app.get("/conversations/{conversation_id}")
async def get_conversation(
    request: Request,
    conversation_id: str,
    session: Session = Depends(get_session),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    conv = session.exec(
        select(models.Conversation).where(
            models.Conversation.conversation_id == conversation_id
        )
    ).first()

    if not conv:
        return JSONResponse(
            status_code=404,
            content={"detail": "Conversation introuvable"},
        )

    messages = session.exec(
        select(models.Message)
        .where(models.Message.conversation_id == conversation_id)
        .order_by(models.Message.sent_at.asc())
    ).all()

    return {
        "ok": True,
        "conversation": {
            "id": str(conv.conversation_id),
            "title": conv.title,
        },
        "messages": [{"role": m.role, "content": m.content} for m in messages],
    }


# ------------------------------------------------------------------
# Chat streaming endpoint
# ------------------------------------------------------------------


@app.post("/chat/stream")
async def chat_stream_endpoint(
    request: Request,
    data: ChatRequest,
    session: Session = Depends(get_session),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    sso_id = session.exec(
    select(models.User.sso_id).where(models.User.email == user["email"])
    ).first()

    if not sso_id:
        return JSONResponse(
            status_code=404,
            content={"detail": "Utilisateur introuvable"},
        )

    now = datetime.utcnow()
    conversation_id = data.conversation_id

    if not conversation_id:
        conversation_id = uuid.uuid4()
        title = data.message[:47] + "..." if len(data.message) > 47 else data.message

        new_conv = models.Conversation(
            conversation_id=conversation_id,
            title=title,
            status="active",
            context_type="chat_libre",
            started_at=now,
            updated_at=now,
            sso_id=sso_id,
        )

        session.add(new_conv)
        session.commit()

    user_msg = models.Message(
        message_id=uuid.uuid4(),
        role="user",
        content=data.message,
        sent_at=now,
        conversation_id=conversation_id,
    )

    session.add(user_msg)
    session.commit()

    all_messages = session.exec(
        select(models.Message)
        .where(models.Message.conversation_id == conversation_id)
        .order_by(models.Message.sent_at.asc())
    ).all()

    history = [{"role": m.role, "content": m.content} for m in all_messages[-10:]]

    full_response = []

    def save_answer():
        assistant_msg = models.Message(
            message_id=uuid.uuid4(),
            role="assistant",
            content="".join(full_response),
            sent_at=datetime.utcnow(),
            conversation_id=conversation_id,
        )

        session.add(assistant_msg)

        conv = session.exec(
            select(models.Conversation).where(
                models.Conversation.conversation_id == conversation_id
            )
        ).first()

        if conv:
            conv.updated_at = datetime.utcnow()
            session.add(conv)

        session.commit()

    def generate():
        for chunk in chat_stream_with_history(
            history, report_failure=report_caught_exception
        ):
            full_response.append(chunk)
            yield f"data: {chunk}\n\n"

        yield f"data: [CONV_ID:{conversation_id}]\n\n"
        yield "data: [DONE]\n\n"

        # The response has started, so the request's context is closed and no
        # longer captures what leaves here.
        try:
            save_answer()
        except Exception as e:
            report_caught_exception(e)
            raise

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ------------------------------------------------------------------
# Chat reset
# ------------------------------------------------------------------


@app.post("/chat/reset")
async def chat_reset_endpoint():
    reset_conversation()

    return {
        "ok": True,
        "message": "Conversation reinitialisee",
    }


# ------------------------------------------------------------------
# Chat complete response
# ------------------------------------------------------------------


@app.post("/chat/complete")
async def chat_complete_endpoint(data: ChatRequest):
    try:
        response = chat(data.message)

        return {
            "ok": True,
            "response": response,
        }

    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={
                "ok": False,
                "error": str(e),
            },
        )


# ------------------------------------------------------------------
# Run app
# ------------------------------------------------------------------


if __name__ == "__main__":
    uvicorn.run(
        app,
        host="0.0.0.0",
        port=8000,
    )