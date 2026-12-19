"""Pulls payments straight from Razorpay (test mode), so finance need not wait for the export."""
import time
from datetime import datetime, timezone

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ingest.service import upsert
from app.models import Payment, Upload

PAGE = 100
RETRIES = 3
# A refunded payment was captured first; the refund is tracked separately.
STATUS = {"captured": "captured", "refunded": "captured", "failed": "failed"}


class RazorpayError(Exception):
    """Message is safe to show to the user."""


class RazorpayClient:
    def __init__(self, key_id: str, key_secret: str, transport=None, sleep=time.sleep):
        if not key_id or not key_secret:
            raise RazorpayError("Razorpay is not connected. Set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET.")
        if not key_id.startswith("rzp_test_"):
            raise RazorpayError("Only Razorpay test keys (rzp_test_...) are allowed.")
        self.sleep = sleep
        self.http = httpx.Client(base_url="https://api.razorpay.com/v1", auth=(key_id, key_secret),
                                 timeout=10, transport=transport)

    def _get(self, path: str, params: dict) -> dict:
        for attempt in range(RETRIES + 1):
            if attempt:
                self.sleep(2 ** (attempt - 1))  # 1, 2, 4 seconds
            try:
                r = self.http.get(path, params=params)
            except httpx.TransportError:
                continue
            if r.status_code == 401:
                raise RazorpayError("Razorpay refused the login. Check the Razorpay keys.")
            if r.status_code == 429 or r.status_code >= 500:
                continue
            if r.status_code != 200:
                raise RazorpayError(f"Razorpay rejected the request (HTTP {r.status_code}).")
            return r.json()
        raise RazorpayError("Razorpay is not responding. Try again in a few minutes.")

    def _list(self, path: str, start: datetime, end: datetime):
        skip = 0
        while True:
            items = self._get(path, {"from": int(start.timestamp()), "to": int(end.timestamp()) - 1,
                                     "count": PAGE, "skip": skip})["items"]
            yield from items
            if len(items) < PAGE:
                return
            skip += PAGE

    def fetch_payments(self, start: datetime, end: datetime) -> list[dict]:
        payments = [p for p in self._list("/payments", start, end)
                    if p["status"] in STATUS and p["currency"] == "INR"]
        if not payments:
            return []
        # A payment only knows Razorpay's order ID; the store's ID is that order's receipt.
        receipts = {o["id"]: o.get("receipt") or "" for o in self._list("/orders", start, end)}
        return [{
            "gateway": "razorpay", "payment_id": p["id"],
            "order_id": receipts.get(p.get("order_id"), "").strip().upper(),
            "amount": p["amount"], "status": STATUS[p["status"]], "method": p.get("method") or "",
            # The API's fee includes tax, the export's does not. Keep the export's meaning.
            "fee": (p.get("fee") or 0) - (p.get("tax") or 0), "tax": p.get("tax") or 0,
            "created_at": datetime.fromtimestamp(p["created_at"], timezone.utc), "source": "api",
        } for p in payments]


def sync_payments(session: Session, client: RazorpayClient, start: datetime, end: datetime) -> int:
    """Save fetched payments. Rows from an uploaded file are never replaced. Returns rows changed."""
    from_file = set(session.scalars(select(Payment.payment_id).where(
        Payment.gateway == "razorpay", Payment.source == "file")))
    rows = [r for r in client.fetch_payments(start, end) if r["payment_id"] not in from_file]
    inserted, updated, same = upsert(session, Payment, ("gateway", "payment_id"), rows)
    session.add(Upload(filename="Razorpay API", kind="razorpay_api", inserted=inserted, updated=updated,
                       unchanged=same))
    session.commit()
    return inserted + updated
