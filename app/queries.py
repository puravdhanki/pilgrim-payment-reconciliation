"""Reads shared by the JSON API and the pages."""
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ExceptionRow, Order, Payment, ReconRun, Resolution, Upload, WebhookEvent
from app.recon.catalog import CATALOG, is_urgent
from app.recon.ledger import Ledger, ist_day, month_of
from app.recon.service import latest_run, load_dataset, run_month


def last_change(session: Session) -> datetime | None:
    times = [session.scalar(select(func.max(Upload.uploaded_at))),
             session.scalar(select(func.max(WebhookEvent.received_at)))]
    return max((t for t in times if t), default=None)


def current_run(session: Session, month: str) -> ReconRun:
    """The latest result, worked out again if files or webhooks arrived since."""
    run, changed = latest_run(session, month), last_change(session)
    if run is None or (changed and changed >= run.created_at):
        run = session.get(ReconRun, run_month(session, month))
    return run


def exceptions(session: Session, run: ReconRun, issue_type: str = "") -> list[dict]:
    """A run's exceptions with finance's decisions: open first, then urgent, then largest."""
    query = select(ExceptionRow).where(ExceptionRow.run_id == run.id)
    if issue_type:
        query = query.where(ExceptionRow.issue_type == issue_type)
    decided = {(r.issue_type, r.order_id, r.payment_id): r for r in session.scalars(select(Resolution))}
    rows = []
    for e in session.scalars(query):
        r, kind = decided.get((e.issue_type, e.order_id, e.payment_id)), CATALOG[e.issue_type]
        rows.append({"id": e.id, "issue_type": e.issue_type, "order_id": e.order_id, "payment_id": e.payment_id,
                     "amount": e.amount, "explanation": e.explanation, "label": kind.label, "action": kind.action,
                     "urgent": is_urgent(e.issue_type, e.amount), "status": r.status if r else "open",
                     "note": r.note if r else ""})
    return sorted(rows, key=lambda e: (e["status"] != "open", not e["urgent"], -e["amount"], e["id"]))


def webhook_status(session: Session) -> dict:
    count, last = session.execute(select(func.count(), func.max(WebhookEvent.received_at))).one()
    return {"events": count, "last_received": last}


def trail(session: Session, reference: str) -> dict | None:
    """Follow one order from the store to the bank. Accepts an order ID or a payment ID."""
    reference = reference.strip()
    order_id = reference.upper()
    order = session.scalar(select(Order).where(Order.order_id == order_id))
    payment = None
    if order is None:
        payment = session.scalar(select(Payment).where(
            (Payment.payment_id == reference) | (Payment.order_id == order_id)).limit(1))
        if payment is None:
            return None
        order_id = payment.order_id
        order = session.scalar(select(Order).where(Order.order_id == order_id))
    month = month_of(ist_day(order.created_at if order else payment.created_at))
    ledger = Ledger(load_dataset(session), month)

    def bank(ref: str, sent: date) -> dict:
        return {"status": "received" if ref in ledger.bank else "missing", "ref": ref, "date": sent}

    payments = []
    for p in ledger.attempts.get(order_id, []):
        item = next(iter(ledger.items.get((p.gateway, "payment", p.payment_id), [])), None)
        payments.append({
            "payment_id": p.payment_id, "gateway": p.gateway, "amount": p.amount, "status": p.status,
            "created_at": p.created_at, "source": p.source,
            "settlement": item and {"id": item.settlement_id, "date": item.settled_on, "net": item.net,
                                    "fees": item.fee + item.tax},
            "bank": item and bank(item.utr, item.settled_on)})
    return {
        "order": order and {"order_id": order.order_id, "total": order.total, "created_at": order.created_at,
                            "payment_method": order.payment_method, "financial_status": order.financial_status,
                            "delivery_status": order.delivery_status, "delivered_at": order.delivered_at},
        "order_id": order_id, "month": month, "payments": payments,
        "refunds": [{"refund_id": r.refund_id, "payment_id": r.payment_id, "amount": r.amount, "status": r.status,
                     "created_at": r.created_at} for r in ledger.ds.refunds if r.order_id == order_id],
        "cod": [{"awb": c.awb, "courier": c.courier, "collected": c.collected, "remitted": c.remitted,
                 "date": c.remittance_date, "bank": bank(c.remittance_ref, c.remittance_date)}
                for c in ledger.remits.get(order_id, [])],
        "issues": [e for e in exceptions(session, current_run(session, month)) if e["order_id"] == order_id],
    }
