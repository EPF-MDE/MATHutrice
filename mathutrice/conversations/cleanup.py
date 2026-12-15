from datetime import datetime, timedelta
from typing import Optional

import posthog
from sqlmodel import delete, func, select

from mathutrice import models, production_signals
from mathutrice.database import Session, engine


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
    with Session(engine) as session:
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
