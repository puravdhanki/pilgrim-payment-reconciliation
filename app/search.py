"""Find orders by whatever finance has in hand: an ID, an email, an amount or a bank reference."""
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import ColumnElement, and_, case, false, func, or_, select
from sqlalchemy.orm import Session

from app import queries
from app.models import CodRemittance, Order, Payment, Refund, SettlementItem
from app.recon.ledger import IST

PAGE = 25
WAYS = {  # what to search by -> (name, example)
    "any": ("Anything", "Order ID, payment ID, email, amount, AWB or UTR"),
    "order": ("Order ID", "PG102291, or just 2291"),
    "payment": ("Payment or refund ID", "pay_Lr9HXVJYqVwKiR"),
    "email": ("Customer email", "kabir.7861@example.com"),
    "amount": ("Amount", "799.20"),
    "awb": ("Courier AWB", "905349757445"),
    "transfer": ("Bank or settlement reference", "UTR128753348080"),
}
METHODS = {"prepaid": "Paid online", "cod": "Cash on delivery", "none": "No payment due"}


@dataclass(frozen=True)
class Filters:
    month: str = ""
    start: date | None = None
    end: date | None = None
    method: str = ""
    gateway: str = ""
    problems: bool = False

    def used(self) -> bool:
        return self != Filters()


def paise(text: str) -> int | None:
    """'₹1,299.50' -> 129950. None if the text is not an amount."""
    text = re.sub(r"^(₹|rs\.?|inr)\s*", "", text.strip(), flags=re.I).replace(",", "")
    found = re.fullmatch(r"([0-9]{1,9})(?:\.([0-9]{1,2}))?", text)
    return int(found[1]) * 100 + int((found[2] or "").ljust(2, "0")) if found else None


def _has(column, text: str) -> ColumnElement[bool]:
    return func.lower(column).contains(text.lower(), autoescape=True)


def _by_payment(q: str) -> ColumnElement[bool]:
    return or_(Order.order_id.in_(select(Payment.order_id).where(_has(Payment.payment_id, q))),
               Order.order_id.in_(select(Refund.order_id).where(_has(Refund.refund_id, q))))


def _by_transfer(q: str) -> ColumnElement[bool]:
    """Every order inside a settlement batch or a courier's transfer."""
    inside = select(SettlementItem.entity_id).where(or_(_has(SettlementItem.utr, q), _has(SettlementItem.settlement_id, q)))
    return or_(Order.order_id.in_(select(Payment.order_id).where(Payment.payment_id.in_(inside))),
               Order.order_id.in_(select(Refund.order_id).where(Refund.refund_id.in_(inside))),
               Order.order_id.in_(select(CodRemittance.order_id).where(_has(CodRemittance.remittance_ref, q))))


def _matches(q: str, by: str) -> ColumnElement[bool]:
    amount = paise(q)
    ways = {"order": _has(Order.order_id, q),
            "payment": _by_payment(q),
            "email": _has(Order.customer_email, q),
            "amount": false() if amount is None else Order.total == amount,
            "awb": Order.order_id.in_(select(CodRemittance.order_id).where(_has(CodRemittance.awb, q))),
            "transfer": _by_transfer(q)}
    return ways[by] if by in ways else or_(*ways.values())


def is_exact_id(session: Session, q: str) -> bool:
    """True if the text is one whole order ID or payment ID, so its story can open straight away."""
    return bool(q) and session.scalar(select(
        select(Order.id).where(Order.order_id == q.upper()).exists()
        | select(Payment.id).where(or_(Payment.payment_id == q, Payment.order_id == q.upper())).exists()))


def _day_start(day: date) -> datetime:
    return datetime.combine(day, time(), IST)


def find_orders(session: Session, q: str, by: str, filters: Filters, months: list[str], page: int = 1) -> dict:
    """One page of matching orders, newest first, each with the problems found on it."""
    q, where = q.strip(), []
    if q:
        where.append(_matches(q, by))
    if filters.month:
        where.append(Order.month == filters.month)
    if filters.start:
        where.append(Order.created_at >= _day_start(filters.start))
    if filters.end:
        where.append(Order.created_at < _day_start(filters.end) + timedelta(days=1))
    if filters.method:
        where.append(Order.payment_method == filters.method)
    if filters.gateway:
        where.append(Order.gateway == filters.gateway)
    if filters.problems:
        where.append(or_(false(), *(and_(Order.month == m, Order.order_id.in_(_problems(session, m)))
                                    for m in ([filters.month] if filters.month else months))))
    count = session.scalar(select(func.count()).select_from(Order).where(*where)) or 0
    pages = max(1, -(-count // PAGE))
    page = min(max(page, 1), pages)
    # A number can be part of an order ID or of an email. Order IDs come first.
    order_by = [Order.created_at.desc(), Order.id.desc()]
    if q:
        order_by.insert(0, case((_has(Order.order_id, q), 0), else_=1))
    found = session.scalars(select(Order).where(*where).order_by(*order_by).limit(PAGE).offset((page - 1) * PAGE)).all()
    problems = {m: _problems(session, m) for m in {o.month for o in found}}
    rows = [{"order_id": o.order_id, "month": o.month, "created_at": o.created_at, "email": o.customer_email,
             "total": o.total, "method": o.payment_method, "gateway": o.gateway,
             "problems": problems[o.month].get(o.order_id, [])} for o in found]
    return {"count": count, "page": page, "pages": pages, "orders": rows}


def _problems(session: Session, month: str) -> dict[str, list[dict]]:
    """Order ID -> its problems that month."""
    found: dict[str, list[dict]] = {}
    for e in queries.exceptions(session, queries.current_run(session, month)):
        if e["order_id"]:
            found.setdefault(e["order_id"], []).append({"label": e["label"], "status": e["status"]})
    return found
