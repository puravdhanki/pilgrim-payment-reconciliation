"""Lookups shared by the rules: what belongs to what, and to which month.

Everything is linked by ID. Amounts are only compared after the link is known.
"""
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from functools import cached_property

from app.recon.types import BankLine, Dataset, Order, Payment, Refund, SettlementItem

IST = timezone(timedelta(hours=5, minutes=30))
CLAIMS_PAID = {"paid", "refunded", "partially_refunded"}
RETURNED = {"rto", "returned", "cancelled", "undelivered"}
GATEWAY_GRACE_DAYS = 3   # normal settlement is 1-2 days after capture
BANK_GRACE_DAYS = 1      # a payout can reach the bank the next day
COD_GRACE_DAYS = 10      # agreed with the couriers
SETTLEMENT_LAG = {"razorpay": 2, "cashfree": 1}
STRAY_SHARE = 0.05
CHECKOUT_TIME = timedelta(minutes=30)  # an order and its payment can straddle midnight


def ist_day(t: datetime) -> date:
    return t.astimezone(IST).date()


def month_of(d: date) -> str:
    return f"{d:%Y-%m}"


@dataclass
class Batch:
    """One bank transfer: a gateway settlement or a courier remittance."""
    kind: str          # SETTLEMENT | REMITTANCE
    sender: str
    ref: str           # what the bank narration shows
    label: str         # what finance calls it
    paid_on: date
    parts: list[tuple[str | None, int]] = field(default_factory=list)  # (month, net paise)

    @property
    def net(self) -> int:
        return sum(n for _, n in self.parts)

    def share(self, month: str) -> int:
        return sum(n for m, n in self.parts if m == month)

    @property
    def owner(self) -> str | None:
        """The month that reports a partial shortage: the one with most of the batch's money."""
        size = Counter()
        for month, net in self.parts:
            if month:
                size[month] += abs(net)
        return min(size, key=lambda m: (-size[m], m), default=None)


class Ledger:
    def __init__(self, ds: Dataset, month: str):
        self.ds, self.month = ds, month
        self.order = {o.order_id: o for o in ds.orders}
        self.payment = {(p.gateway, p.payment_id): p for p in ds.payments}
        self.refund = {(r.gateway, r.refund_id): r for r in ds.refunds}
        self.dispute = {(c.gateway, c.dispute_id): c for c in ds.chargebacks}
        self.items = defaultdict(list)
        for i in ds.settlement_items:
            self.items[i.gateway, i.item_type, i.entity_id].append(i)
        self.attempts = defaultdict(list)
        for p in sorted(ds.payments, key=lambda p: p.created_at):
            self.attempts[p.order_id].append(p)
        self.refunds_on = defaultdict(list)
        for r in sorted(ds.refunds, key=lambda r: r.created_at):
            self.refunds_on[r.gateway, r.payment_id].append(r)
        self.remits = defaultdict(list)
        for c in sorted(ds.remittances, key=lambda c: c.remittance_date):
            self.remits[c.order_id].append(c)
        self.settled_up_to: dict[str, date] = {}
        for i in ds.settlement_items:
            self.settled_up_to[i.gateway] = max(i.settled_on, self.settled_up_to.get(i.gateway, i.settled_on))
        first = date.fromisoformat(month + "-01")
        self.month_end = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        self.orders = [o for o in ds.orders if month_of(ist_day(o.created_at)) == month]

    # ---- dates ----

    @cached_property
    def as_of(self) -> date:
        """The last day we have evidence for: the end of the bank statement."""
        if self.ds.bank_lines:
            return max(b.date for b in self.ds.bank_lines)
        days = ([ist_day(p.created_at) for p in self.ds.payments]
                + [i.settled_on for i in self.ds.settlement_items]
                + [c.remittance_date for c in self.ds.remittances])
        return max(days, default=date.fromisoformat(self.month + "-01"))

    # Other months share the database, so "is this file loaded?" is asked per month: either it
    # holds something of this month, or it reaches past the month's end.

    @cached_property
    def settled_gateways(self) -> set[str]:
        """Gateways whose settlements for this month are loaded."""
        used = {p.gateway for p in self.month_payments if self.items.get((p.gateway, "payment", p.payment_id))}
        return used | {g for g, last in self.settled_up_to.items() if last >= self.month_end}

    @cached_property
    def remitted_up_to(self) -> date | None:
        return max((c.remittance_date for c in self.ds.remittances), default=None)

    @cached_property
    def remittances_loaded(self) -> bool:
        return any(o.order_id in self.remits for o in self.orders)

    @cached_property
    def refunds_loaded(self) -> bool:
        latest = max((ist_day(r.created_at) for r in self.ds.refunds), default=None)
        return bool(self.month_refunds) or (latest is not None and latest >= self.month_end - timedelta(days=3))

    @cached_property
    def bank_loaded(self) -> bool:
        return bool(self.ds.bank_lines) and (self.as_of >= self.month_end or any(
            b.owner == self.month and b.ref in self.bank for b in self.batches))

    def payment_month(self, p: Payment) -> str:
        o = self.order.get(p.order_id)
        return month_of(ist_day(o.created_at if o else p.created_at))

    def refund_month(self, r: Refund) -> str:
        p = self.payment.get((r.gateway, r.payment_id))
        if p:
            return self.payment_month(p)
        o = self.order.get(r.order_id)
        return month_of(ist_day(o.created_at if o else r.created_at))

    def dispute_month(self, c) -> str:
        p = self.payment.get((c.gateway, c.payment_id))
        return self.payment_month(p) if p else month_of(c.opened_at)

    def is_known(self, i: SettlementItem) -> bool:
        table = {"payment": self.payment, "refund": self.refund, "adjustment": self.dispute}[i.item_type]
        return (i.gateway, i.entity_id) in table

    def item_month(self, i: SettlementItem) -> str:
        key = (i.gateway, i.entity_id)
        if self.is_known(i):
            if i.item_type == "payment":
                return self.payment_month(self.payment[key])
            if i.item_type == "refund":
                return self.refund_month(self.refund[key])
            return self.dispute_month(self.dispute[key])
        return month_of(i.settled_on - timedelta(days=SETTLEMENT_LAG.get(i.gateway, 1)))

    # ---- payments ----

    def is_captured(self, p: Payment) -> bool:
        # A settled payment was captured, whatever the payments file says.
        return p.status == "captured" or bool(self.items.get((p.gateway, "payment", p.payment_id)))

    def captures(self, order_id: str) -> list[Payment]:
        return [p for p in self.attempts.get(order_id, []) if self.is_captured(p)]

    def split(self, o: Order) -> tuple[list[Payment], list[Payment]]:
        """(payments that pay for the order, extra charges)."""
        caps = self.captures(o.order_id)
        if len(caps) < 2 or sum(p.amount for p in caps) == o.total:  # one payment, or paid in parts
            return caps, []
        # Keep the first charge of the right amount, unless finance chose that one to refund in full.
        keep = min(caps, key=lambda p: (self.refund_attempted(p) >= p.amount, p.amount != o.total, p.created_at))
        return [keep], [p for p in caps if p is not keep]

    @cached_property
    def duplicates(self) -> list[Payment]:
        return [p for o in self.orders for p in self.split(o)[1]]

    @cached_property
    def orphans(self) -> list[Payment]:
        """Money taken this month for an order the store does not have."""
        return [p for p in self.ds.payments
                if p.order_id not in self.order and self.is_captured(p) and self.payment_month(p) == self.month]

    @cached_property
    def month_payments(self) -> list[Payment]:
        return [p for o in self.orders for p in self.captures(o.order_id)] + self.orphans

    @cached_property
    def _covered(self) -> set[tuple[str, str]]:
        """Months each gateway's payments files really cover. A month needs a real share of the
        rows: exports contain the odd stray row from the neighbouring month."""
        rows = Counter((p.gateway, self._export_month(p.gateway, p.created_at))
                       for p in self.ds.payments if p.source == "file")
        busiest = Counter()
        for (gateway, _), n in rows.items():
            busiest[gateway] = max(busiest[gateway], n)
        return {key for key, n in rows.items() if n >= STRAY_SHARE * busiest[key[0]]}

    @staticmethod
    def _export_month(gateway: str, t: datetime) -> str:
        # Razorpay exports a UTC month, Cashfree an IST month.
        return month_of(t.astimezone(timezone.utc if gateway == "razorpay" else IST).date())

    def export_covers(self, o: Order) -> bool:
        """Would this order's payment appear in a payments file we have loaded?"""
        if o.gateway not in SETTLEMENT_LAG:  # the store did not say which gateway took the payment
            return bool(self._covered)
        at_edge = self._export_month(o.gateway, o.created_at) != month_of(ist_day(o.created_at))
        if at_edge and (o.gateway not in self.settled_gateways or any(
                i.gateway == o.gateway and i.item_type == "payment" for i in self.unknown_items)):
            # The gateway settled payments we have no row for, so the files have a hole here.
            # Without this month's settlements we cannot tell, so do not accuse anyone.
            return False
        return all((o.gateway, self._export_month(o.gateway, t)) in self._covered
                   for t in (o.created_at, o.created_at + CHECKOUT_TIME))

    def claims_paid(self, o: Order) -> bool:
        return o.payment_method != "cod" and o.total > 0 and o.financial_status in CLAIMS_PAID

    @cached_property
    def export_gap(self) -> list[Order]:
        """Paid orders whose payment is missing only because no loaded file covers that time."""
        return [o for o in self.orders if self.claims_paid(o) and not self.attempts.get(o.order_id)
                and not self.export_covers(o)]

    @cached_property
    def unknown_items(self) -> list[SettlementItem]:
        return [i for i in self.ds.settlement_items if not self.is_known(i) and self.item_month(i) == self.month]

    def is_overdue(self, p: Payment) -> bool:
        taken = ist_day(p.created_at)
        return (p.gateway in self.settled_gateways
                and taken + timedelta(days=SETTLEMENT_LAG.get(p.gateway, 1)) <= self.settled_up_to[p.gateway]
                and (self.as_of - taken).days > GATEWAY_GRACE_DAYS)

    def agreed_fees(self, p: Payment) -> int:
        """Webhooks carry no fee, so fall back to what the settlement charged."""
        if p.source == "webhook":
            items = self.items.get((p.gateway, "payment", p.payment_id))
            return items[0].fee + items[0].tax if items else 0
        return p.fee + p.tax

    @cached_property
    def unknown_deductions(self) -> list[SettlementItem]:
        """Money a gateway took for a refund or dispute that no file explains."""
        return [i for i in self.unknown_items if i.net < 0
                and (i.item_type == "adjustment" or (i.item_type == "refund" and self.refunds_loaded))]

    # ---- refunds ----

    @cached_property
    def month_refunds(self) -> list[Refund]:
        return [r for r in self.ds.refunds if self.refund_month(r) == self.month]

    def failed_refunds_owed(self, gateway: str, payment_id: str) -> dict[str, int]:
        """Refund ID -> paise the customer is still owed, for refunds that failed on one payment.

        A later attempt for the same amount replaces an earlier failure. The customer is never
        owed more than the payment less what already reached them.
        """
        tries = self.refunds_on.get((gateway, payment_id), [])
        p = self.payment.get((gateway, payment_id))
        room = p.amount - self.refunded(p) if p else sum(r.amount for r in tries)
        owed = {}
        for n, r in enumerate(tries):
            if r.status != "failed" or any(
                    x.amount == r.amount or (x.status == "processed" and x.amount > r.amount) for x in tries[n + 1:]):
                continue
            owed[r.refund_id] = max(0, min(r.amount, room))
            room -= owed[r.refund_id]
        return owed

    def refund_due(self, r: Refund) -> int:
        """What this refund is worth to the customer: its amount, or what is still owed if it failed."""
        if r.status == "processed":
            return r.amount
        if not r.payment_id:
            return r.amount
        return self.failed_refunds_owed(r.gateway, r.payment_id).get(r.refund_id, 0)

    def refunded(self, p: Payment) -> int:
        return sum(r.amount for r in self.refunds_on.get((p.gateway, p.payment_id), []) if r.status == "processed")

    def refund_attempted(self, p: Payment) -> int:
        return self.refunded(p) + sum(self.failed_refunds_owed(p.gateway, p.payment_id).values())

    def deducted(self, gateway: str, kind: str, entity_id: str) -> int:
        return -sum(i.net for i in self.items.get((gateway, kind, entity_id), []))

    def refund_not_sent(self, o: Order) -> int:
        """For an order marked refunded: how much no refund record accounts for."""
        if o.financial_status != "refunded" or not self.refunds_loaded:
            return 0
        return max(0, sum(p.amount - self.refund_attempted(p) for p in self.split(o)[0]))

    # ---- cash on delivery ----

    def cod_due(self, o: Order) -> int:
        if o.payment_method != "cod" or self.captures(o.order_id):
            return 0
        if o.delivery_status in RETURNED and not self.remits.get(o.order_id):
            return 0
        return o.total

    def cod_received(self, o: Order) -> int:
        return sum(c.remitted for c in self.remits.get(o.order_id, []))

    def cod_is_overdue(self, o: Order) -> bool:
        """Late, and the courier's file reaches far enough to have shown the money."""
        if o.delivered_at is None or self.remitted_up_to is None:
            return False
        due_by = ist_day(o.delivered_at) + timedelta(days=COD_GRACE_DAYS)
        return self.as_of > due_by and self.remitted_up_to >= due_by

    def cod_gap(self, o: Order) -> tuple[int, int]:
        """(missing, still on its way) for a COD order."""
        gap = max(0, self.cod_due(o) - self.cod_received(o))
        if self.cod_is_overdue(o):
            return gap, 0
        # Cash the courier says it collected but did not pass on is missing whatever the date.
        held = sum(max(0, c.collected - c.remitted) for c in self.remits.get(o.order_id, []))
        return min(gap, held), gap - min(gap, held)

    # ---- bank ----

    @cached_property
    def bank(self) -> dict[str, int]:
        """Reference in the narration -> money in, less anything reversed."""
        found = defaultdict(int)
        for b in self.ds.bank_lines:
            for token in set(re.split(r"[/\s]+", b.narration)):
                found[token] += b.credit - b.debit
        return dict(found)

    @cached_property
    def bank_start(self) -> date | None:
        return min((b.date for b in self.ds.bank_lines), default=None)

    def bank_should_show(self, b: Batch) -> bool:
        return (self.bank_loaded and b.paid_on >= self.bank_start
                and (self.as_of - b.paid_on).days > BANK_GRACE_DAYS)

    @cached_property
    def batches(self) -> list[Batch]:
        """Every transfer that carries some of this month's money."""
        found: dict[tuple, Batch] = {}
        for i in self.ds.settlement_items:
            key = ("SETTLEMENT", i.gateway, i.utr or i.settlement_id)
            batch = found.setdefault(key, Batch("SETTLEMENT", i.gateway.title(), key[2], i.settlement_id, i.settled_on))
            batch.parts.append((self.item_month(i), i.net))
        for c in self.ds.remittances:
            key = ("REMITTANCE", c.courier, c.remittance_ref)
            batch = found.setdefault(key, Batch("REMITTANCE", c.courier, c.remittance_ref, c.remittance_ref,
                                                c.remittance_date))
            o = self.order.get(c.order_id)
            batch.parts.append((month_of(ist_day(o.created_at)) if o else None, c.remitted))
        return [b for b in found.values() if any(m == self.month for m, _ in b.parts)]

    @cached_property
    def unmatched_credits(self) -> list[tuple[BankLine, str, str]]:
        """(line, sender, reference) for gateway and courier credits no loaded file explains."""
        known = {i.utr or i.settlement_id for i in self.ds.settlement_items}
        known |= {c.remittance_ref for c in self.ds.remittances}
        out = []
        for b in self.ds.bank_lines:
            parts = [x.strip() for x in b.narration.split("/")]
            if b.credit <= 0 or len(parts) < 3 or parts[1] in known or month_of(b.date - timedelta(days=2)) != self.month:
                continue
            payer = parts[2].lower()
            gateway = next((g for g in SETTLEMENT_LAG if g in payer), None)
            if gateway and gateway in self.settled_gateways and b.date <= self.settled_up_to[gateway]:
                out.append((b, gateway.title(), parts[1]))
            elif parts[0].upper() == "IMPS" and "cod" in payer.split() and self.remittances_loaded \
                    and b.date <= self.remitted_up_to:
                out.append((b, "a courier", parts[1]))
        return out
