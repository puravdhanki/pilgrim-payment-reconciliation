"""Saves a parsed file. Loading the same file again changes nothing."""
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import delete, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.ingest.parsers import IST, ParsedFile, ParseError, parse_file
from app.models import (BankLine, Chargeback, CodRemittance, Order, Payment, Refund,
                        SettlementItem, Upload)

SETTLEMENT_KEY = ("gateway", "settlement_id", "item_type", "entity_id")
# Which table a file fills, and the columns that identify one row in it.
TARGETS = {
    "store_orders": (Order, ("order_id",)),
    "razorpay_payments": (Payment, ("gateway", "payment_id")),
    "cashfree_payments": (Payment, ("gateway", "payment_id")),
    "refunds": (Refund, ("refund_id",)),
    "chargebacks": (Chargeback, ("dispute_id",)),
    "razorpay_settlements": (SettlementItem, SETTLEMENT_KEY),
    "cashfree_settlements": (SettlementItem, SETTLEMENT_KEY),
    "cod_remittances": (CodRemittance, ("awb", "remittance_ref")),
    "bank_statement": (BankLine, ()),  # lines carry no ID, see save_statement
}
MAY_BE_EMPTY = {"refunds", "chargebacks"}  # a month can have none
ATTEMPTS = 3


class MonthClash(ParseError):
    """The file reuses order IDs that belong to another month."""


@dataclass
class UploadResult:
    kind: str
    inserted: int
    updated: int
    unchanged: int


def upsert(session: Session, model, key: tuple, rows: list[dict]) -> tuple[int, int, int]:
    """Insert new rows, update changed ones. Returns (inserted, updated, unchanged)."""
    if not rows:
        return 0, 0, 0
    fields = list(rows[0])
    columns = [getattr(model, f) for f in fields]
    existing = {}
    for found in session.execute(select(model.id, *columns)):
        values = dict(zip(fields, found[1:]))
        existing[tuple(values[k] for k in key)] = (found[0], values)
    new, changed, same = [], [], 0
    for row in rows:
        old = existing.get(tuple(row[k] for k in key))
        if old is None:
            new.append(row)
        elif old[1] != row:
            changed.append({"id": old[0], **row})
        else:
            same += 1
    if new:
        session.execute(insert(model), new)
    if changed:
        session.execute(update(model), changed)
    return len(new), len(changed), same


def save_statement(session: Session, rows: list[dict]) -> tuple[int, int, int]:
    """Save bank lines. A corrected statement replaces the old one; a different one is added.

    The running balance is not part of a line's identity: correcting one line changes the
    balance on every line after it.
    """
    def identity(r):
        return r["date"], r["narration"], r["credit"], r["debit"]
    days = [r["date"] for r in rows]
    stored = defaultdict(list)
    for b in session.scalars(select(BankLine).where(BankLine.date.between(min(days), max(days)))
                             .order_by(BankLine.id)):
        stored[b.date, b.narration, b.credit, b.debit].append(b)
    total = sum(map(len, stored.values()))
    new, changed, matched = [], 0, 0
    for row in rows:
        same = stored.get(identity(row))
        if not same:
            new.append(row)
            continue
        line = same.pop(0)
        matched += 1
        if line.balance != row["balance"]:
            line.balance = row["balance"]
            changed += 1
    left = [b.id for lines in stored.values() for b in lines]
    if left and matched * 2 >= total:  # mostly the same lines, so this is the same statement again
        session.execute(delete(BankLine).where(BankLine.id.in_(left)))
        changed += len(left)
    if new:
        session.execute(insert(BankLine), new)
    return len(new), changed, len(rows) - len(new)


def refuse_reused_order_ids(session: Session, rows: list[dict]) -> None:
    """Order IDs must be unique across months, or one month would overwrite another."""
    known = {order_id: t for order_id, t in session.execute(select(Order.order_id, Order.created_at))}
    for row in rows:
        old = known.get(row["order_id"])
        if old and f"{old.astimezone(IST):%Y%m}" != f"{row['created_at'].astimezone(IST):%Y%m}":
            raise MonthClash(0, "", f"Order {row['order_id']} is already loaded for {old.astimezone(IST):%B %Y}. "
                                    f"Two months cannot share order IDs. Clear all data first, then load this month.")


def merge(kind: str, key: tuple, rows: list[dict]) -> list[dict]:
    """One row per key. Repeated settlement lines are separate movements, so they add up."""
    unique: dict[tuple, dict] = {}
    for row in rows:
        k = tuple(row[f] for f in key)
        if k not in unique:
            unique[k] = dict(row)
        elif TARGETS[kind][0] is SettlementItem:
            for f in ("amount", "fee", "tax"):
                unique[k][f] += row[f]
        elif unique[k] != row:
            raise ParseError(0, key[-1], f"{k[-1]} appears twice with different values")
    return list(unique.values())


def save(session: Session, parsed: ParsedFile) -> tuple[int, int, int]:
    if parsed.kind == "bank_statement":
        return save_statement(session, parsed.rows)
    if parsed.kind == "store_orders":
        refuse_reused_order_ids(session, parsed.rows)
    model, key = TARGETS[parsed.kind]
    return upsert(session, model, key, merge(parsed.kind, key, parsed.rows))


def ingest(session: Session, filename: str, data: bytes) -> UploadResult:
    """One file, one transaction: either every row is saved or none is."""
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ParseError(1, "", "This is not a CSV text file. Export it as CSV (UTF-8).") from None
    parsed = parse_file(content)
    if not parsed.rows and parsed.kind not in MAY_BE_EMPTY:
        raise ParseError(1, "", "The file has a header but no rows.")
    for attempt in range(1, ATTEMPTS + 1):
        try:
            counts = save(session, parsed)
            session.add(Upload(filename=filename[:200], kind=parsed.kind, inserted=counts[0],
                               updated=counts[1], unchanged=counts[2]))
            session.commit()
            return UploadResult(parsed.kind, *counts)
        except IntegrityError:
            # A webhook saved one of these payments after we looked. Look again.
            session.rollback()
            if attempt == ATTEMPTS:
                raise
