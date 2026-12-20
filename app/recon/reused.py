"""Tells apart orders from different months that share an order ID.

Some stores restart their numbering. The engine links records by order ID, so an ID used in two
months is first given a private suffix, and each payment, refund and COD transfer is tied to the
order it belongs to. Nothing outside the engine sees the suffix.
"""
import re
from collections import defaultdict
from dataclasses import replace

from app.recon.ledger import CHECKOUT_TIME, ist_day, month_of
from app.recon.types import Dataset

MARK = "\x1f"  # never appears in an uploaded file


def plain(text: str) -> str:
    """Remove the private suffixes from an ID or a sentence."""
    return re.sub(MARK + r"\d{4}-\d\d", "", text)


def separate(ds: Dataset) -> Dataset:
    same_id = defaultdict(list)
    for o in ds.orders:
        same_id[o.order_id].append(o)
    reused = {k: sorted(v, key=lambda o: o.created_at) for k, v in same_id.items() if len(v) > 1}
    if not reused:
        return ds

    def private(o) -> str:
        return f"{o.order_id}{MARK}{month_of(ist_day(o.created_at))}"

    def at_time(order_id: str, when) -> str:
        """The newest order that already existed at that moment."""
        if order_id not in reused:
            return order_id
        placed = [o for o in reused[order_id] if o.created_at <= when + CHECKOUT_TIME]
        return private(placed[-1] if placed else reused[order_id][0])

    def of_remittance(c) -> str:
        if c.order_id not in reused:
            return c.order_id
        cod = [o for o in reused[c.order_id] if o.payment_method == "cod"] or reused[c.order_id]
        delivered = [o for o in cod if o.delivered_at and ist_day(o.delivered_at) <= c.remittance_date] or cod[:1]
        # Both may be waiting for cash. The amount only chooses between orders with the same ID.
        return private(max(delivered, key=lambda o: (o.total == c.collected, o.created_at)))

    payments = [replace(p, order_id=at_time(p.order_id, p.created_at)) for p in ds.payments]
    paid_for = {(p.gateway, p.payment_id): p.order_id for p in payments}
    return replace(
        ds,
        orders=[replace(o, order_id=private(o)) if o.order_id in reused else o for o in ds.orders],
        payments=payments,
        refunds=[replace(r, order_id=paid_for.get((r.gateway, r.payment_id)) or at_time(r.order_id, r.created_at))
                 if r.order_id in reused else r for r in ds.refunds],
        remittances=[replace(c, order_id=of_remittance(c)) for c in ds.remittances])
