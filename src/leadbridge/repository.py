from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .models import WebhookEvent, Job

from sqlalchemy import select, func



def insert_event(session: Session, event_id: str, payload: dict[str, str]) -> int | None:
    statement = (
        insert(WebhookEvent)
        .values(event_id=event_id, payload=payload)
        .on_conflict_do_nothing(index_elements=[WebhookEvent.event_id])
        .returning(WebhookEvent.id)
    )
    return session.execute(statement).scalar_one_or_none()


def get_event_by_id(session: Session, event_id: str) -> WebhookEvent | None:
    statement = select(WebhookEvent).where(WebhookEvent.event_id == event_id)
    return session.execute(statement).scalar_one_or_none()

def create_job(session: Session, webhook_event_id: int) -> None:
    session.add(Job(webhook_event_id=webhook_event_id))

def get_next_available_job(session: Session) -> Job | None:
    stmt = (
        select(Job)
        .where(Job.status == "pending", Job.available_at <= func.now())
        .order_by(Job.available_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    return session.scalar(stmt)