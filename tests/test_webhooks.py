import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_session
from app.main import app
from app.models import Payment, Refund, WebhookEvent

SECRET = "test-secret"


@pytest.fixture
def client(engine, monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", SECRET)

    def override():
        with Session(engine) as s:
            yield s
    app.dependency_overrides[get_session] = override
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.clear()


def event(id="evt_1", type="payment.captured", at="2026-11-01T10:00:00+05:30", **data):
    base = {"gateway": "razorpay", "payment_id": "pay_1", "order_id": "PG1", "amount": 799.2}
    return {"id": id, "type": type, "created_at": at, "data": base | data}


def send(client, evt, secret=SECRET):
    body = evt if isinstance(evt, bytes) else json.dumps(evt).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return client.post("/webhooks/payments", content=body, headers={"X-Signature": sig}).status_code


def test_valid_event_is_stored_in_paise(client, session):
    assert send(client, event()) == 200
    p = session.scalars(select(Payment)).one()
    assert (p.amount, p.status, p.source, p.order_id) == (79920, "captured", "webhook", "PG1")


def test_repeat_and_resend_under_new_id_count_once(client, session):
    assert [send(client, event()), send(client, event()), send(client, event(id="evt_2"))] == [200] * 3
    assert len(session.scalars(select(Payment)).all()) == 1
    assert len(session.scalars(select(WebhookEvent)).all()) == 2


def test_forged_or_unsigned_is_rejected_and_not_stored(client, session):
    assert send(client, event(), secret="wrong") == 401
    assert client.post("/webhooks/payments", json=event()).status_code == 401
    assert client.post("/webhooks/payments", json=event(), headers={"X-Signature": "é".encode()}).status_code == 401
    assert not session.scalars(select(WebhookEvent)).all()


def test_missing_server_secret_rejects_everything(client, monkeypatch):
    monkeypatch.setenv("WEBHOOK_SECRET", "")
    assert send(client, event(), secret="") >= 400


def test_late_failed_event_does_not_undo_a_capture(client, session):
    send(client, event(id="evt_2", at="2026-11-01T10:05:00+05:30"))
    send(client, event(id="evt_1", type="payment.failed"))
    assert session.scalars(select(Payment)).one().status == "captured"


def test_capture_after_failure_wins(client, session):
    send(client, event(type="payment.failed"))
    send(client, event(id="evt_2"))
    assert session.scalars(select(Payment)).one().status == "captured"


def test_refund_before_its_payment_is_kept(client, session):
    assert send(client, event(type="refund.processed", refund_id="rfnd_1", amount=100)) == 200
    r = session.scalars(select(Refund)).one()
    assert (r.refund_id, r.amount, r.status) == ("rfnd_1", 10000, "processed")


def test_older_refund_event_does_not_replace_newer(client, session):
    send(client, event(id="b", type="refund.processed", refund_id="r", at="2026-11-02T10:00:00+05:30"))
    send(client, event(id="a", type="refund.failed", refund_id="r", at="2026-11-01T10:00:00+05:30"))
    assert session.scalars(select(Refund)).one().status == "processed"


def test_webhook_never_overwrites_a_file_payment(client, session):
    from app.ingest.service import ingest
    ingest(session, "a.csv", b"id,order_receipt,amount,currency,status,method,fee,tax,created_at\n"
                             b"pay_1,PG1,50000,INR,captured,upi,200,36,1793489711\n")
    send(client, event())
    session.expire_all()
    assert session.scalars(select(Payment)).one().amount == 50000


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"id":"e"}',
                                  json.dumps(event(amount="abc")).encode(),
                                  json.dumps(event(gateway=None)).encode(),
                                  json.dumps(event(type="refund.processed")).encode()])
def test_signed_but_malformed_is_400(client, session, body):
    assert send(client, body) == 400
    assert not session.scalars(select(WebhookEvent)).all()


def test_unknown_type_is_recorded_but_ignored(client, session):
    assert send(client, event(type="order.paid")) == 200
    assert not session.scalars(select(Payment)).all()
    assert len(session.scalars(select(WebhookEvent)).all()) == 1


def test_null_order_id_is_stored_blank(client, session):
    assert send(client, event(order_id=None)) == 200
    assert session.scalars(select(Payment)).one().order_id == ""
