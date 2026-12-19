from datetime import datetime, timezone

import httpx
import pytest
from sqlalchemy import select

from app.models import Payment
from app.razorpay_client import RazorpayClient, RazorpayError, sync_payments

START, END = datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 12, 1, tzinfo=timezone.utc)


def pay(n, **extra):
    return {"id": f"pay_{n}", "order_id": f"order_{n}", "amount": 10000, "currency": "INR", "status": "captured",
            "method": "upi", "fee": 236, "tax": 36, "created_at": 1794000000 + n} | extra


def client(handler, key="rzp_test_x"):
    return RazorpayClient(key, "secret", transport=httpx.MockTransport(handler), sleep=lambda s: None)


def serve(payments):
    def handler(request):
        skip = int(request.url.params["skip"])
        if request.url.path.endswith("/orders"):
            items = [{"id": p["order_id"], "receipt": "PG" + p["id"][4:]} for p in payments]
        else:
            items = payments
        return httpx.Response(200, json={"items": items[skip:skip + 100]})
    return handler


def test_pages_are_combined_and_fee_is_split_from_tax():
    rows = client(serve([pay(n) for n in range(150)])).fetch_payments(START, END)
    assert len(rows) == 150
    assert rows[0]["order_id"] == "PG0"
    assert (rows[0]["fee"], rows[0]["tax"]) == (200, 36)  # the API's fee includes tax; the export's does not


def test_statuses():
    rows = client(serve([pay(1, status="refunded"), pay(2, status="failed", fee=None, tax=None),
                         pay(3, status="authorized")])).fetch_payments(START, END)
    assert [r["status"] for r in rows] == ["captured", "failed"]


def test_retries_then_succeeds():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429) if len(calls) < 3 else serve([pay(1)])(request)
    assert len(client(handler).fetch_payments(START, END)) == 1


def test_gives_up_after_three_retries():
    calls = []

    def handler(request):
        calls.append(1)
        raise httpx.ConnectError("down")
    with pytest.raises(RazorpayError, match="not responding"):
        client(handler).fetch_payments(START, END)
    assert len(calls) == 4


def test_bad_keys_are_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(401)
    with pytest.raises(RazorpayError, match="Check the Razorpay keys"):
        client(handler).fetch_payments(START, END)
    assert len(calls) == 1


def test_live_keys_are_refused():
    with pytest.raises(RazorpayError, match="test"):
        client(serve([]), key="rzp_live_x")


def test_sync_twice_adds_nothing_and_never_touches_file_rows(session):
    session.add(Payment(gateway="razorpay", payment_id="pay_1", order_id="PG1", amount=5, status="captured",
                        method="", fee=0, tax=0, created_at=START, source="file"))
    session.commit()
    c = client(serve([pay(1), pay(2)]))
    assert sync_payments(session, c, START, END) == 1
    assert sync_payments(session, c, START, END) == 0
    rows = {p.payment_id: p for p in session.scalars(select(Payment))}
    assert rows["pay_1"].amount == 5 and rows["pay_2"].source == "api"
