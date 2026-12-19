"""One function per kind of problem. Each takes the ledger and yields issues."""
from collections.abc import Iterator

from app.recon.ledger import COD_GRACE_DAYS, Ledger, ist_day
from app.recon.types import Issue


def rs(paise: int) -> str:
    return f"Rs {paise / 100:,.2f}"


def d(day) -> str:
    return f"{day.day} {day:%b %Y}"


def paid_order_payment_failed(l: Ledger) -> Iterator[Issue]:
    for o in l.orders:
        if not l.claims_paid(o) or l.captures(o.order_id):
            continue
        if tries := l.attempts.get(o.order_id):
            p = tries[-1]
            yield Issue("PAID_ORDER_PAYMENT_FAILED", o.order_id, p.payment_id, o.total,
                        f"The store marks this order {o.financial_status}, but its {p.gateway.title()} payment of "
                        f"{rs(p.amount)} failed on {d(ist_day(p.created_at))} and no later payment succeeded.",
                        o.total)
        elif l.export_covers(o):
            yield Issue("PAID_ORDER_NO_PAYMENT", o.order_id, "", o.total,
                        f"The store marks this {rs(o.total)} order {o.financial_status}, but {o.gateway.title()} has no "
                        f"payment attempt for it.", o.total)


def duplicate_payment(l: Ledger) -> Iterator[Issue]:
    for p in l.duplicates:
        left = p.amount - l.refund_attempted(p)
        if left > 0:
            kept = l.split(l.order[p.order_id])[0][0]
            yield Issue("DUPLICATE_PAYMENT", p.order_id, p.payment_id, left,
                        f"The customer was charged twice for one order ({kept.payment_id} and {p.payment_id}, both on "
                        f"{d(ist_day(p.created_at))}) and {rs(left)} has not been refunded.", -left)


def payment_without_order(l: Ledger) -> Iterator[Issue]:
    for p in l.orphans:
        left = p.amount - l.refund_attempted(p)
        if left > 0:
            yield Issue("PAYMENT_WITHOUT_ORDER", p.order_id, p.payment_id, left,
                        f"{p.gateway.title()} captured {rs(p.amount)} on {d(ist_day(p.created_at))} for order "
                        f"{p.order_id or '(blank)'}, which does not exist in the store.", -left)


def amount_mismatch(l: Ledger) -> Iterator[Issue]:
    for o in l.orders:
        kept, _ = l.split(o)
        paid = sum(p.amount for p in kept)
        if kept and paid != o.total:
            gap = o.total - paid
            yield Issue("AMOUNT_MISMATCH", o.order_id, kept[0].payment_id, abs(gap),
                        f"The order total is {rs(o.total)} but the customer paid {rs(paid)}, "
                        f"{rs(abs(gap))} too {'little' if gap > 0 else 'much'}.", gap)


def payment_not_settled(l: Ledger) -> Iterator[Issue]:
    for p in l.month_payments:
        if not l.items.get((p.gateway, "payment", p.payment_id)) and l.is_overdue(p):
            yield Issue("PAYMENT_NOT_SETTLED", p.order_id, p.payment_id, p.amount,
                        f"{p.gateway.title()} captured {rs(p.amount)} on {d(ist_day(p.created_at))} but had not "
                        f"included it in any settlement by {d(l.as_of)}.", p.amount)


def settlement_deduction_mismatch(l: Ledger) -> Iterator[Issue]:
    for p in l.month_payments:
        if items := l.items.get((p.gateway, "payment", p.payment_id)):
            due, got = p.amount - l.agreed_fees(p), sum(i.net for i in items)
            if due != got:
                yield Issue("SETTLEMENT_DEDUCTION_MISMATCH", p.order_id, p.payment_id, abs(due - got),
                            f"After fees this payment should have settled as {rs(due)}, but {p.gateway.title()} "
                            f"settled {rs(got)}.", due - got)
    for r in l.month_refunds:
        taken = l.deducted(r.gateway, "refund", r.refund_id)
        stands = r.status == "processed" or not l.is_retried(r)
        due = r.amount if stands else 0
        if taken and taken != due:
            yield Issue("SETTLEMENT_DEDUCTION_MISMATCH", r.order_id, r.payment_id, abs(taken - due),
                        f"{r.gateway.title()} deducted {rs(taken)} for refund {r.refund_id}, but the amount due was "
                        f"{rs(due)}.", taken - due)


def bank_transfers(l: Ledger) -> Iterator[Issue]:
    for b in l.batches:
        if not l.bank_should_show(b):
            continue
        what = f"{b.sender} reported sending {{}} on {d(b.paid_on)} under reference {b.ref}"
        credited = l.bank.get(b.ref)
        if credited is None:
            share = b.share(l.month)
            if share > 0:
                yield Issue(f"{b.kind}_NOT_IN_BANK", "", b.label, share,
                            what.format(rs(share)) + f", but no such credit is in the bank statement up to "
                            f"{d(l.as_of)}.", share)
        elif credited != b.net and b.owner == l.month:
            gap = b.net - credited
            yield Issue(f"{b.kind}_{'SHORT' if gap > 0 else 'EXCESS'}_IN_BANK", "", b.label, abs(gap),
                        what.format(rs(b.net)) + f", but the bank received {rs(credited)}, {rs(abs(gap))} "
                        f"{'less' if gap > 0 else 'more'}.", gap)


def refund_failed(l: Ledger) -> Iterator[Issue]:
    for r in l.month_refunds:
        if r.status == "failed" and not l.is_retried(r):
            taken = l.deducted(r.gateway, "refund", r.refund_id)
            yield Issue("REFUND_FAILED", r.order_id, r.payment_id, r.amount,
                        f"Refund {r.refund_id} of {rs(r.amount)} failed on {d(ist_day(r.created_at))} and was not "
                        f"retried, so the customer is still owed this money.", 0 if taken else -r.amount)


def refund_not_found(l: Ledger) -> Iterator[Issue]:
    for o in l.orders:
        if l.refund_is_missing(o):
            kept = l.split(o)[0]
            amount = sum(p.amount for p in kept)
            yield Issue("REFUND_NOT_FOUND", o.order_id, kept[0].payment_id, amount,
                        f"The store marks this order refunded, but no refund of {rs(amount)} was ever sent to the "
                        f"gateway.", -amount)


def refund_exceeds_payment(l: Ledger) -> Iterator[Issue]:
    for p in l.month_payments:
        extra = l.refunded(p) - p.amount
        if extra > 0:
            yield Issue("REFUND_EXCEEDS_PAYMENT", p.order_id, p.payment_id, extra,
                        f"Refunds of {rs(l.refunded(p))} were sent against a payment of {rs(p.amount)}.", extra)


def chargeback_deducted(l: Ledger) -> Iterator[Issue]:
    for c in l.ds.chargebacks:
        taken = l.deducted(c.gateway, "adjustment", c.dispute_id)
        if l.dispute_month(c) != l.month or taken <= 0:
            continue
        p = l.payment.get((c.gateway, c.payment_id))
        ending = {"won": "even though we won it, so it should be returned",
                  "open": "and the dispute is still open, so it can be contested",
                  "lost": "and the dispute was lost"}[c.status]
        yield Issue("CHARGEBACK_DEDUCTED", p.order_id if p else "", c.payment_id, taken,
                    f"{c.gateway.title()} deducted {rs(taken)} from a settlement for dispute {c.dispute_id} opened on "
                    f"{d(c.opened_at)}, {ending}.", taken)


def cod(l: Ledger) -> Iterator[Issue]:
    for o in l.orders:
        due, got, remits = l.cod_due(o), l.cod_received(o), l.remits.get(o.order_id)
        if got > due:
            yield Issue("COD_EXCESS_REMITTED", o.order_id, remits[-1].awb, got - due,
                        f"The courier sent {rs(got)} for this order but only {rs(due)} was due.", due - got)
        elif got < due and l.cod_is_overdue(o):
            if remits:
                yield Issue("COD_SHORT_REMITTED", o.order_id, remits[-1].awb, due - got,
                            f"{remits[-1].courier} was due to send {rs(due)} for this delivered order but sent "
                            f"{rs(got)}, {rs(due - got)} short.", due - got)
            else:
                late = (l.as_of - ist_day(o.delivered_at)).days
                yield Issue("COD_NOT_REMITTED", o.order_id, "", due,
                            f"Delivered on {d(ist_day(o.delivered_at))}, but the courier had not sent the {rs(due)} "
                            f"cash after {late} days (limit {COD_GRACE_DAYS}).", due)


RULES = (bank_transfers, cod, payment_not_settled, duplicate_payment, payment_without_order,
         paid_order_payment_failed, chargeback_deducted, refund_failed, refund_not_found,
         refund_exceeds_payment, amount_mismatch, settlement_deduction_mismatch)
