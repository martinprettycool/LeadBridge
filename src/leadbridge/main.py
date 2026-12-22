import uvicorn
from fastapi import FastAPI, Request, HTTPException
import json
from time import time
from dotenv import load_dotenv
import os
from leadbridge.security import verify_webhook
from pydantic import ValidationError
from leadbridge.schemas import LeadCreatedEvent


from fastapi import Depends
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from leadbridge.database import get_session_factory
from leadbridge.service import receive_event_with_session
from leadbridge.exceptions import EventConflictError


load_dotenv()
app = FastAPI(title="LeadBridge")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def main() -> None:
    uvicorn.run(app)


@app.post("/webhooks/leads")
async def receive_webhook(request: Request, session_factory : sessionmaker[Session] = Depends(get_session_factory)):
    payload = await request.body()

    signature = request.headers.get("X-Webhook-Signature")
    timestamp_header = request.headers.get("X-Webhook-Timestamp")

    if not signature or not timestamp_header:
        raise HTTPException(400, detail="Missing webhook headers")

    try:
        timestamp = int(timestamp_header)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid timestamp") from None
    
    if timestamp <= 0 or str(timestamp) != timestamp_header:
        raise HTTPException(status_code=400, detail="Invalid timestamp format")

    secret = os.environ["WEBHOOK_SECRET"].encode("ascii")
    now = int(time())

    if not secret:
        raise RuntimeError("Webhook secret must not be empty")
    
    if not verify_webhook(payload, secret, signature, timestamp, now):
        raise HTTPException(status_code=403, detail="Webhook verification failed")

    try:
        event = LeadCreatedEvent.model_validate_json(payload)
    except ValidationError:
        raise HTTPException(422, detail="Invalid webhook payload") from None

    try:
        return await run_in_threadpool(receive_event_with_session, event, session_factory)
    except EventConflictError:
        raise HTTPException(status_code=409, detail="Conflicting event payload") from None
    
    
