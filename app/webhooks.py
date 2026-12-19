"""Receives gateway events: verify first, store once, apply safely in any order."""
import hashlib
import hmac
import json
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import setting
from app.db import get_session
from app.ingest.parsers import iso_time, to_paise
from app.models import Payment, Refund, WebhookEvent

router = APIRouter()
PAYMENT_STATUS = {"payment.captured": "captured", "payment.failed": "failed"}
REFUND_STATUS = {"refund.processed": "processed", "refund.failed": "failed"}


def signature_ok(body: bytes, signature: str) -> bool:
    secret = setting("WEBHOOK_SECRET")
    if not secret:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    # compare_digest takes the same time wherever the strings differ
    return hmac.compare_digest(expected.encode(), signature.encode())


def order_ref(value) -> str:
    return "" if value is None else str(value).strip().upper()


def apply_event(session: Session, event: dict) -> None:
    """Update the payment or refund an event describes. Raises ValueError or KeyError if malformed."""
    kind, data = event["type"], event["data"]
    if kind in PAYMENT_STATUS or kind in REFUND_STATUS:
        for name in ("gateway", "payment_id", *(["refund_id"] if kind in REFUND_STATUS else [])):
            if not isinstance(data[name], str) or not data[name]:
                raise ValueError(f"{name} must be text")
    at = iso_time(event["created_at"])
    if kind in PAYMENT_STATUS:
        status = PAYMENT_STATUS[kind]
        found = session.scalar(select(Payment).where(
            Payment.gateway == data["gateway"], Payment.payment_id == data["payment_id"]))
        amount = to_paise(str(data["amount"]))
        if found is None:
            session.add(Payment(gateway=data["gateway"], payment_id=data["payment_id"],
                                order_id=order_ref(data["order_id"]), amount=amount,
                                status=status, method="", fee=0, tax=0, created_at=at, source="webhook"))
        # Files are the gateway's final word. Between webhooks, captured beats failed
        # whatever order they arrive in, because a captured payment cannot un-capture.
        elif found.source == "webhook" and status == "captured" and found.status != "captured":
            found.status, found.amount, found.created_at = status, amount, at
    elif kind in REFUND_STATUS:
        found = session.scalar(select(Refund).where(Refund.refund_id == data["refund_id"]))
        amount = to_paise(str(data["amount"]))
        if found is None:
            session.add(Refund(refund_id=data["refund_id"], gateway=data["gateway"],
                               order_id=order_ref(data["order_id"]),
                               payment_id=data["payment_id"], amount=amount,
                               status=REFUND_STATUS[kind], created_at=at, source="webhook"))
        elif found.source == "webhook" and at > found.created_at:
            found.status, found.amount, found.created_at = REFUND_STATUS[kind], amount, at


def receive(session: Session, body: bytes, event: dict) -> bool:
    """Store and apply in one transaction. Returns False if already seen."""
    if session.get(WebhookEvent, event["id"]):
        return False
    session.add(WebhookEvent(event_id=event["id"], type=event["type"], payload=json.loads(body)))
    apply_event(session, event)
    session.commit()
    return True


@router.post("/webhooks/payments")
async def payments_webhook(request: Request, session: Session = Depends(get_session)):
    body = await request.body()
    if not signature_ok(body, request.headers.get("X-Signature", "")):
        raise HTTPException(401, "Invalid signature")
    try:
        event = json.loads(body, parse_float=Decimal)
        if not isinstance(event["id"], str) or not isinstance(event["type"], str):
            raise ValueError("id and type must be text")
        try:
            is_new = await run_in_threadpool(receive, session, body, event)
        except IntegrityError:
            # The same event or payment landed on two connections at once; the other one
            # has committed, so a second attempt sees its row.
            session.rollback()
            is_new = await run_in_threadpool(receive, session, body, event)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        session.rollback()
        raise HTTPException(400, f"Malformed event: {type(e).__name__}") from None
    return {"status": "processed" if is_new else "already processed"}
