"""Runs every rule for a month and proves the totals tie out.

Received money is counted from bank credits, expected money from store orders. They are
worked out separately, so `difference` catches any gap between them that no rule explains.
Problems that do not move our total, such as a credit we cannot place, need their own rule.
"""
from collections import Counter
from dataclasses import replace

from app.recon.ledger import Ledger, month_of
from app.recon.reused import plain
from app.recon.rules import RULES, d, rs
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
    totals, notices = compute_totals(ledger, issues), write_notices(ledger)
    issues = [replace(i, order_id=plain(i.order_id), explanation=plain(i.explanation)) for i in issues]
    return Result(month, ledger.as_of, issues, totals, [plain(n) for n in notices])


def compute_totals(l: Ledger, issues: list[Issue]) -> Totals:
    t = Totals()
    extra_charges = {(p.gateway, p.payment_id) for p in l.duplicates + l.orphans}

    for o in l.orders:
        if l.claims_paid(o) or l.captures(o.order_id):
            t.orders += o.total
        t.orders += l.cod_due(o)
        t.in_transit += l.cod_gap(o)[1]
        t.refunds_owed += l.refund_not_sent(o)

    for p in l.month_payments:
        if l.items.get((p.gateway, "payment", p.payment_id)):
            t.fees += l.agreed_fees(p)
        elif not l.is_overdue(p):
            t.in_transit += p.amount
        if (p.gateway, p.payment_id) not in extra_charges:
            t.refunds_owed -= max(0, l.refunded(p) - p.amount)  # reported as REFUND_EXCEEDS_PAYMENT

    for r in l.month_refunds:
        if (r.gateway, r.payment_id) not in extra_charges:
            t.refunds_owed += l.refund_due(r)
        if r.status == "processed" and not l.items.get((r.gateway, "refund", r.refund_id)):
            t.in_transit -= r.amount  # sent to the customer, not yet taken out of a settlement

    # Orders outside every loaded export, against settled items we have no record for.
    t.unlinked = sum(o.total for o in l.export_gap)
    for i in l.unknown_items:
        if i in l.unknown_deductions:
            continue  # reported as UNKNOWN_DEDUCTION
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
    for gateway in sorted(used):
        if gateway not in l.settled_gateways:
            out.append(f"No {gateway.title()} settlement file for this month is loaded, so its payments count as "
                       f"in transit.")
        elif l.settled_up_to[gateway] < l.month_end:
            out.append(f"{gateway.title()} settlements are loaded up to {d(l.settled_up_to[gateway])}. Later payments "
                       f"count as in transit.")
    if not l.bank_loaded:
        out.append("No bank statement for this month is loaded, so nothing can count as received yet.")
    elif waiting := [b for b in l.batches if b.ref not in l.bank and b.paid_on < l.bank_start]:
        out.append(f"{len(waiting)} transfers were sent before the bank statement starts. Upload the earlier statement.")
    if any(l.cod_due(o) for o in l.orders) and not l.remittances_loaded:
        out.append("No COD remittance file for this month is loaded, so COD money counts as in transit.")
    if not l.refunds_loaded and any("refunded" in o.financial_status for o in l.orders):
        out.append("No refunds file for this month is loaded, so refunds cannot be checked.")
    if l.refunds_loaded and (part := [o for o in l.orders if o.financial_status == "partially_refunded"
                                      and not any(l.refund_attempted(p) for p in l.captures(o.order_id))]):
        out.append(f"{len(part)} orders are marked partially refunded but have no refund record: "
                   f"{', '.join(o.order_id for o in part[:5])}{' and more' if len(part) > 5 else ''}.")
    strangers = [c for c in l.ds.remittances if c.order_id not in l.order and month_of(c.remittance_date) == l.month]
    if strangers:
        out.append(f"{len(strangers)} COD remittances worth {rs(sum(c.remitted for c in strangers))} are for orders "
                   f"not in the store data.")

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
    unexplained = [i for i in l.unknown_items if i not in l.unknown_deductions
                   and not (i.item_type == "payment" and l.export_gap)]
    if unexplained:
        out.append(f"{len(unexplained)} settled items have no matching payment, refund or dispute record.")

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
