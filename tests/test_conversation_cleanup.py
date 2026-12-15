"""The cleanup deletes a conversation, with its messages, once nothing has been
said in it for 24 hours. The clock is the now each test passes.

Run with: uv run pytest tests/test_conversation_cleanup.py
"""

from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlmodel import Session, select

NOW = datetime(2026, 12, 15, 12, 0)


def ago(hours):
    return NOW - timedelta(hours=hours)


@pytest.fixture
def cleanup(app):
    from mathutrice.conversations import cleanup as module

    return module


@pytest.fixture
def conversation(app):
    """Stores a conversation started, and spoken in, at the given times."""
    from mathutrice import models

    def store(started_at, messages=()):
        with Session(app.engine) as session:
            user = models.User(
                sso_id=uuid4(),
                created_at=started_at,
                role="Student",
                email=f"{uuid4()}@epfedu.fr",
                name="Eleve",
            )
            session.add(user)
            session.commit()

            conversation = models.Conversation(
                conversation_id=uuid4(),
                status="active",
                started_at=started_at,
                updated_at=started_at,
                title="Trigonométrie",
                sso_id=user.sso_id,
            )
            session.add(conversation)
            session.commit()
            conversation_id = conversation.conversation_id

            for sent_at in messages:
                session.add(
                    models.Message(
                        message_id=uuid4(),
                        role="user",
                        content="Bonjour",
                        sent_at=sent_at,
                        conversation_id=conversation_id,
                    )
                )
            session.commit()
            return conversation_id

    return store


def left(app, conversation_id):
    """What remains of it: the conversation, and its number of messages."""
    from mathutrice import models

    with Session(app.engine) as session:
        kept = session.get(models.Conversation, conversation_id) is not None
        messages = session.exec(
            select(models.Message).where(
                models.Message.conversation_id == conversation_id
            )
        ).all()
        return kept, len(messages)


def test_a_conversation_started_25_hours_ago_and_used_1_hour_ago_survives(
    cleanup, app, conversation
):
    in_use = conversation(ago(25), [ago(25), ago(1)])

    cleanup.delete_old_conversations(now=NOW)

    assert left(app, in_use) == (True, 2)


def test_a_conversation_silent_for_more_than_24_hours_is_deleted_with_its_messages(
    cleanup, app, conversation
):
    silent = conversation(ago(30), [ago(30), ago(25)])

    cleanup.delete_old_conversations(now=NOW)

    assert left(app, silent) == (False, 0)


def test_a_conversation_without_a_message_counts_from_its_start(
    cleanup, app, conversation
):
    old, recent = conversation(ago(25)), conversation(ago(23))

    cleanup.delete_old_conversations(now=NOW)

    assert left(app, old) == (False, 0)
    assert left(app, recent) == (True, 0)
