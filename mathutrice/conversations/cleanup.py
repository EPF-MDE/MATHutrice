from datetime import datetime, timedelta
from typing import Optional

import posthog
from sqlmodel import delete, func, select

from mathutrice import models, production_signals
from mathutrice.database import Session, engine


CLEANUP_JOB = "mathutrice-cleanup"


def cleanup_old_conversations():
    if not production_signals.posthog_client:
        return delete_old_conversations()

    with posthog.new_context(client=production_signals.posthog_client):
        posthog.identify_context(CLEANUP_JOB)
        delete_old_conversations()


def delete_old_conversations(now: Optional[datetime] = None):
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
