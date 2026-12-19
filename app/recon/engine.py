"""Runs every rule for a month and proves the totals tie out.

Received money is counted from bank credits, expected money from store orders. They are
worked out separately, so `difference` is a real check: anything the rules fail to explain
shows up there.
"""
from collections import Counter

from app.recon.ledger import Ledger
from app.recon.rules import RULES, rs
from app.recon.types import Dataset, Issue, Result, Totals


def reconcile(ds: Dataset, month: str) -> Result:
    ledger = Ledger(ds, month)
    if not ledger.orders:
        captured = [p for p in ledger.orphans]
        notices = [f"No store orders are loaded for {month}. Upload the store orders file to reconcile it."]
        if captured:
            notices.append(f"{len(captured)} captured payments worth {rs(sum(p.amount for p in captured))} are "
                           f"waiting for it. They are not counted as received.")
        return Result(month, ledger.as_of, [], Totals(), notices)
    issues = [issue for rule in RULES for issue in rule(ledger)]
    issues.sort(key=lambda i: (-i.amount, i.issue_type, i.order_id, i.payment_id))
    return Result(month, ledger.as_of, issues, compute_totals(ledger, issues), write_notices(ledger))


def compute_totals(l: Ledger, issues: list[Issue]) -> Totals:
    t = Totals()
    extra_charges = {(p.gateway, p.payment_id) for p in l.duplicates + l.orphans}

    for o in l.orders:
        if l.claims_paid(o) or l.captures(o.order_id):
            t.orders += o.total
        due, got = l.cod_due(o), l.cod_received(o)
        t.orders += due
        if got < due and not l.cod_is_overdue(o):
            t.in_transit += due - got
        if l.refund_is_missing(o):
            t.refunds_owed += sum(p.amount for p in l.split(o)[0])

    for p in l.month_payments:
        if l.items.get((p.gateway, "payment", p.payment_id)):
            t.fees += l.agreed_fees(p)
        elif not l.is_overdue(p):
            t.in_transit += p.amount
        if (p.gateway, p.payment_id) not in extra_charges:
            t.refunds_owed -= max(0, l.refunded(p) - p.amount)  # reported as REFUND_EXCEEDS_PAYMENT

    for r in l.month_refunds:
        owed = r.status == "processed" or not l.is_retried(r)
        if owed and (r.gateway, r.payment_id) not in extra_charges:
            t.refunds_owed += r.amount
        if r.status == "processed" and not l.items.get((r.gateway, "refund", r.refund_id)):
            t.in_transit -= r.amount  # sent to the customer, not yet taken out of a settlement

    # Orders outside every loaded export, against settled items we have no record for.
    t.unlinked = sum(o.total for o in l.export_gap)
    for i in l.unknown_items:
        t.fees += i.fee + i.tax
        t.unlinked -= i.amount

    for b in l.batches:
        credited = l.bank.get(b.ref)
        share = b.share(l.month)
        if credited is not None:
            t.received += share - (b.net - credited if b.owner == l.month else 0)
        elif not l.bank_should_show(b) or share <= 0:
            t.in_transit += share

    t.shortfalls = sum(i.effect for i in issues if i.effect > 0)
    t.excess = -sum(i.effect for i in issues if i.effect < 0)
    return t


def write_notices(l: Ledger) -> list[str]:
    """Things finance should know that are not problems."""
    out = []
    used = {p.gateway for p in l.month_payments}
    for gateway in sorted(used - l.settled_gateways):
        out.append(f"No {gateway.title()} settlement file is loaded, so its payments count as in transit.")
    if not l.ds.bank_lines:
        out.append("No bank statement is loaded, so nothing can count as received yet.")
    elif waiting := [b for b in l.batches if b.ref not in l.bank and b.paid_on < l.bank_start]:
        out.append(f"{len(waiting)} transfers were sent before the bank statement starts. Upload the earlier statement.")
    if not l.ds.remittances and any(l.cod_due(o) for o in l.orders):
        out.append("No COD remittance file is loaded, so all COD money counts as in transit.")

    if l.export_gap:
        total = sum(o.total for o in l.export_gap)
        text = (f"{len(l.export_gap)} paid orders worth {rs(total)} fall outside the payment export "
                f"(Razorpay exports a UTC month, which starts at 5:30 am IST).")
        unknown = [i for i in l.unknown_items if i.item_type == "payment"]
        if len(unknown) == len(l.export_gap) and sum(i.amount for i in unknown) == total:
            text += " The same number and value of payments were settled, so the money is accounted for."
        else:
            text += " Load webhooks or the previous month's export to confirm them."
        out.append(text)
    elif l.unknown_items:
        out.append(f"{len(l.unknown_items)} settled items have no matching payment, refund or dispute record.")

    late = Counter(p.gateway for p in l.ds.payments if p.order_id not in l.order and l.is_captured(p)
                   and p.source == "file" and l.payment_month(p) > l.month
                   and l._export_month(p.gateway, p.created_at) == l.month)
    for gateway, n in late.items():
        out.append(f"{n} payments in the {gateway.title()} export belong to the next month in India time "
                   f"and were left out.")

    pending = [c for c in l.ds.chargebacks if c.status != "won" and l.dispute_month(c) == l.month
               and not l.items.get((c.gateway, "adjustment", c.dispute_id))]
    if pending:
        out.append(f"{len(pending)} disputes worth {rs(sum(c.amount for c in pending))} have not been deducted yet. "
                   f"Expect them in a later settlement.")
    return out
