import uuid
from contextlib import aclosing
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
from mathutrice.fonctions_python.chatbot import chat_stream_with_history
from mathutrice.llm_client import each_in_a_thread, in_a_thread
from mathutrice.production_signals import report_caught_exception
from mathutrice.templating import templates

router = APIRouter()


class ClosingStreamingResponse(StreamingResponse):
    async def __call__(self, scope, receive, send):
        async with aclosing(self.body_iterator):
            await super().__call__(scope, receive, send)


@router.get("/chat", response_class=HTMLResponse)
async def chat_page(
    request: Request,
    session: Session = Depends(get_session, scope="function"),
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


class ChatRequest(BaseModel):
    message: str
    conversation_id: Optional[str] = None


@router.get("/conversations")
async def list_conversations(
    request: Request,
    session: Session = Depends(get_session, scope="function"),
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


def find_own_conversation(
    conversation_id: str, email: str, session: Session
) -> Optional[models.Conversation]:
    try:
        parsed_id = uuid.UUID(conversation_id)
    except ValueError:
        return None

    return session.exec(
        select(models.Conversation)
        .join(models.User)
        .where(
            models.Conversation.conversation_id == parsed_id,
            models.User.email == email,
        )
    ).first()


def conversation_not_found():
    return JSONResponse(
        status_code=404,
        content={"detail": "Conversation introuvable"},
    )


@router.get("/conversations/{conversation_id}")
async def get_conversation(
    request: Request,
    conversation_id: str,
    session: Session = Depends(get_session, scope="function"),
):
    user = get_current_user(request)

    if not user:
        return JSONResponse(status_code=401, content={"detail": "Non connecté"})

    conv = find_own_conversation(conversation_id, user["email"], session)

    if not conv:
        return conversation_not_found()

    messages = session.exec(
        select(models.Message)
        .where(models.Message.conversation_id == conv.conversation_id)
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


@router.post("/chat/stream")
async def chat_stream_endpoint(
    request: Request,
    data: ChatRequest,
    session: Session = Depends(get_session, scope="function"),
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

    if data.conversation_id:
        conv = find_own_conversation(data.conversation_id, user["email"], session)

        if not conv:
            return conversation_not_found()

        conversation_id = conv.conversation_id

    else:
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
    session.close()

    full_response = []

    def save_answer():
        with session:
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

    async def generate():
        answer = chat_stream_with_history(
            history, report_failure=report_caught_exception
        )

        async with aclosing(each_in_a_thread(answer)) as chunks:
            async for chunk in chunks:
                full_response.append(chunk)
                yield f"data: {chunk}\n\n"

        yield f"data: [CONV_ID:{conversation_id}]\n\n"
        yield "data: [DONE]\n\n"

        try:
            await in_a_thread(save_answer)
        except Exception as e:
            report_caught_exception(e)
            raise

    return ClosingStreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
