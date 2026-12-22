from sqlalchemy.orm import Session

from leadbridge.schemas import LeadCreatedEvent
from leadbridge.repository import insert_event, get_event_by_id, create_job
from leadbridge.exceptions import EventConflictError
from leadbridge.repository import get_next_available_job
from sqlalchemy.orm import sessionmaker

def receive_event(session: Session, event: LeadCreatedEvent) -> dict[str, str]:
    payload = event.model_dump(mode="json")

    with session.begin():
        inserted_id = insert_event(session, event.event_id, payload)

        if inserted_id is None:
            stored = get_event_by_id(session, event.event_id)

            if stored is None:
                raise RuntimeError("Existing event not found")

            if stored.payload != payload:
                raise EventConflictError("Conflicting event payload")
     
        else:
            create_job(session, inserted_id)
        


    return {"event_id": event.event_id, "status": "accepted"}

def claim_next_job(session: Session) -> int | None:
    with session.begin():
        job = get_next_available_job(session)
        if job is None:
            return None
        job.status = "running"
        job.attempts += 1
        return job.id


def receive_event_with_session(event: LeadCreatedEvent, session_factory: sessionmaker[Session]) -> dict[str, str]:
    with session_factory() as session:
        return receive_event(session, event)