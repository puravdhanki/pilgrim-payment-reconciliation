"""Saves a parsed file. Loading the same file again changes nothing."""
from dataclasses import dataclass

from sqlalchemy import insert, select, update
from sqlalchemy.orm import Session

from app.ingest.parsers import ParseError, parse_file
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
    # Bank lines carry no ID; the running balance makes the whole line unique.
    "bank_statement": (BankLine, ("date", "narration", "credit", "debit", "balance")),
}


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


def ingest(session: Session, filename: str, data: bytes) -> UploadResult:
    """One file, one transaction: either every row is saved or none is."""
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ParseError(1, "", "This is not a CSV text file. Export it as CSV (UTF-8).") from None
    parsed = parse_file(content)
    if not parsed.rows:
        raise ParseError(1, "", "The file has a header but no rows.")
    model, key = TARGETS[parsed.kind]
    unique: dict[tuple, dict] = {}
    for row in parsed.rows:
        k = tuple(row[f] for f in key)
        if unique.setdefault(k, row) != row:
            raise ParseError(0, key[-1], f"{k[-1]} appears twice with different values")
    counts = upsert(session, model, key, list(unique.values()))
    session.add(Upload(filename=filename[:200], kind=parsed.kind, inserted=counts[0],
                       updated=counts[1], unchanged=counts[2]))
    session.commit()
    return UploadResult(parsed.kind, *counts)
