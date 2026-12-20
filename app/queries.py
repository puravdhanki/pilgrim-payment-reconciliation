"""Reads shared by the JSON API and the pages."""
from collections import defaultdict
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Decision, ExceptionRow, ReconRun, WebhookEvent
from app.recon.catalog import CATALOG, is_urgent
from app.recon.ledger import Ledger, ist_day, month_of
from app.recon.reused import plain
from app.recon.service import inputs_loaded, latest_run, limits, load_dataset, run_month


def current_run(session: Session, month: str) -> ReconRun:
    """The latest result, worked out again if files or webhooks arrived since."""
    run = latest_run(session, month)
    if run is None or run.inputs != inputs_loaded(session):
        run = session.get(ReconRun, run_month(session, month))
    return run


def exceptions(session: Session, run: ReconRun, issue_type: str = "") -> list[dict]:
    """A run's exceptions with finance's decisions: open first, then urgent, then largest."""
    query = select(ExceptionRow).where(ExceptionRow.run_id == run.id)
    if issue_type:
        query = query.where(ExceptionRow.issue_type == issue_type)
    decided = defaultdict(list)
    for d in session.scalars(select(Decision).where(Decision.month == run.month).order_by(Decision.id)):
        decided[d.issue_type, d.order_id, d.payment_id].append(d)
    large = limits(session).urgent_amount
    rows = []
    for e in session.scalars(query):
        history, kind = decided.get((e.issue_type, e.order_id, e.payment_id), []), CATALOG[e.issue_type]
        rows.append({"id": e.id, "issue_type": e.issue_type, "order_id": e.order_id, "payment_id": e.payment_id,
                     "amount": e.amount, "explanation": e.explanation, "label": kind.label, "action": kind.action,
                     "urgent": is_urgent(e.issue_type, e.amount, large),
                     "status": history[-1].status if history else "open",
                     "note": history[-1].note if history else "",
                     "history": [{"status": d.status, "note": d.note, "by": d.made_by, "at": d.made_at}
                                 for d in history]})
    return sorted(rows, key=lambda e: (e["status"] != "open", not e["urgent"], -e["amount"], e["id"]))


def webhook_status(session: Session) -> dict:
    count, last = session.execute(select(func.count(), func.max(WebhookEvent.received_at))).one()
    return {"events": count, "last_received": last}


def trail(session: Session, reference: str, month: str = "") -> dict | None:
    """Follow one order from the store to the bank. Accepts an order ID or a payment ID.

    If several months use the same order ID, `month` picks one and the newest is the default.
    """
    reference = reference.strip()
    order_id = reference.upper()
    ds = load_dataset(session)
    orders = sorted((o for o in ds.orders if plain(o.order_id) == order_id), key=lambda o: o.created_at, reverse=True)
    payment = None
    if not orders:
        payment = next((p for p in ds.payments if p.payment_id == reference or p.order_id == order_id), None)
        if payment is None:
            return None
        orders = [o for o in ds.orders if o.order_id == payment.order_id]
    months = [month_of(ist_day(o.created_at)) for o in orders]
    order = orders[months.index(month) if month in months else 0] if orders else None
    key = order.order_id if order else payment.order_id  # the engine's private ID, see recon/reused.py
    order_id = plain(key)
    month = month_of(ist_day(order.created_at if order else payment.created_at))
    ledger = Ledger(ds, month)

    def bank(ref: str, sent: date) -> dict:
        return {"status": "received" if ref in ledger.bank else "missing", "ref": ref, "date": sent}

    payments = []
    for p in ledger.attempts.get(key, []):
        item = next(iter(ledger.items.get((p.gateway, "payment", p.payment_id), [])), None)
        payments.append({
            "payment_id": p.payment_id, "gateway": p.gateway, "amount": p.amount, "status": p.status,
            "created_at": p.created_at, "source": p.source,
            "settlement": item and {"id": item.settlement_id, "date": item.settled_on, "net": item.net,
                                    "fees": item.fee + item.tax},
            "bank": item and bank(item.utr, item.settled_on)})
    return {
        "order": order and {"order_id": order_id, "total": order.total, "created_at": order.created_at,
                            "payment_method": order.payment_method, "financial_status": order.financial_status,
                            "delivery_status": order.delivery_status, "delivered_at": order.delivered_at},
        "order_id": order_id, "month": month, "months": months, "payments": payments,
        "refunds": [{"refund_id": r.refund_id, "payment_id": r.payment_id, "amount": r.amount, "status": r.status,
                     "created_at": r.created_at} for r in ledger.ds.refunds if r.order_id == key],
        "cod": [{"awb": c.awb, "courier": c.courier, "collected": c.collected, "remitted": c.remitted,
                 "date": c.remittance_date, "bank": bank(c.remittance_ref, c.remittance_date)}
                for c in ledger.remits.get(key, [])],
        "issues": [e for e in exceptions(session, current_run(session, month)) if e["order_id"] == order_id],
    }
