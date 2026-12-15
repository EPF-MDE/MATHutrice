import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Request
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    StreamingResponse,
)
from pydantic import BaseModel
from sqlmodel import select

from mathutrice import models
from mathutrice.auth import get_current_user
from mathutrice.database import Session, get_session
from mathutrice.fonctions_python.chatbot import (
    chat,
    chat_stream_with_history,
    reset_conversation,
)
from mathutrice.production_signals import report_caught_exception
from mathutrice.templating import templates

router = APIRouter()


# ------------------------------------------------------------------
# CHAT PAGE
# ------------------------------------------------------------------


@router.get("/chat", response_class=HTMLResponse)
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
# Pydantic models
# ------------------------------------------------------------------


class ChatRequest(BaseModel):
    message: str
    conversation_id: Optional[str] = None


# ------------------------------------------------------------------
# CONVERSATIONS — liste les conversations de l'utilisateur
# ------------------------------------------------------------------


@router.get("/conversations")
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


@router.get("/conversations/{conversation_id}")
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


@router.post("/chat/stream")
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


@router.post("/chat/reset")
async def chat_reset_endpoint():
    reset_conversation()

    return {
        "ok": True,
        "message": "Conversation reinitialisee",
    }


# ------------------------------------------------------------------
# Chat complete response
# ------------------------------------------------------------------


@router.post("/chat/complete")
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
