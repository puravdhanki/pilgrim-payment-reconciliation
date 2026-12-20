"""Plain data used by the engine. No database, no web framework."""
from dataclasses import dataclass, field
from datetime import date, datetime


@dataclass(frozen=True)
class Order:
    order_id: str
    created_at: datetime
    total: int
    payment_method: str
    gateway: str
    financial_status: str
    delivery_status: str
    delivered_at: datetime | None


@dataclass(frozen=True)
class Payment:
    gateway: str
    payment_id: str
    order_id: str
    amount: int
    status: str
    fee: int
    tax: int
    created_at: datetime
    source: str


@dataclass(frozen=True)
class Refund:
    refund_id: str
    gateway: str
    order_id: str
    payment_id: str
    amount: int
    status: str
    created_at: datetime


@dataclass(frozen=True)
class Chargeback:
    dispute_id: str
    gateway: str
    payment_id: str
    amount: int
    status: str
    opened_at: date


@dataclass(frozen=True)
class SettlementItem:
    gateway: str
    settlement_id: str
    item_type: str
    entity_id: str
    amount: int
    fee: int
    tax: int
    settled_on: date
    utr: str

    @property
    def net(self) -> int:
        return self.amount - self.fee - self.tax


@dataclass(frozen=True)
class CodRemittance:
    courier: str
    awb: str
    order_id: str
    collected: int
    remitted: int
    remittance_ref: str
    remittance_date: date


@dataclass(frozen=True)
class BankLine:
    date: date
    narration: str
    credit: int
    debit: int


@dataclass(frozen=True)
class Limits:
    """Days allowed before money counts as late, and the size that makes a problem urgent."""
    gateway_days: int = 3         # normal settlement is 1-2 days after capture
    cod_days: int = 10            # agreed with the couriers
    urgent_amount: int = 500000   # paise


@dataclass
class Dataset:
    orders: list[Order] = field(default_factory=list)
    payments: list[Payment] = field(default_factory=list)
    refunds: list[Refund] = field(default_factory=list)
    chargebacks: list[Chargeback] = field(default_factory=list)
    settlement_items: list[SettlementItem] = field(default_factory=list)
    remittances: list[CodRemittance] = field(default_factory=list)
    bank_lines: list[BankLine] = field(default_factory=list)
    limits: Limits = Limits()


@dataclass(frozen=True)
class Issue:
    issue_type: str
    order_id: str
    payment_id: str
    amount: int        # always positive, paise
    explanation: str
    effect: int = 0    # + money we are short of, - money we hold that is not ours, 0 neither


@dataclass
class Totals:
    """expected = received + in_transit + unlinked + shortfalls - excess + difference"""
    orders: int = 0
    fees: int = 0
    refunds_owed: int = 0
    received: int = 0
    in_transit: int = 0
    unlinked: int = 0
    shortfalls: int = 0
    excess: int = 0

    @property
    def expected(self) -> int:
        return self.orders - self.fees - self.refunds_owed

    @property
    def difference(self) -> int:
        return self.expected - (self.received + self.in_transit + self.unlinked
                                + self.shortfalls - self.excess)


@dataclass
class Result:
    month: str
    as_of: date
    issues: list[Issue]
    totals: Totals
    notices: list[str]
