"""Tables. All money is integer paise; all timestamps are UTC."""
from datetime import date, datetime, timezone

from sqlalchemy import JSON, BigInteger, Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator


class UtcDateTime(TypeDecorator):
    """Stores UTC and always returns an aware datetime (SQLite drops the zone)."""
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        return None if value is None else value.replace(tzinfo=timezone.utc)


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {int: BigInteger().with_variant(Integer, "sqlite"),
                           datetime: UtcDateTime, str: String, date: Date}


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (UniqueConstraint("month", "order_id"),)  # a store may restart its numbering
    id: Mapped[int] = mapped_column(primary_key=True)
    month: Mapped[str]  # YYYY-MM in India time
    order_id: Mapped[str]
    created_at: Mapped[datetime]
    customer_email: Mapped[str]
    total: Mapped[int]
    payment_method: Mapped[str]
    gateway: Mapped[str]
    financial_status: Mapped[str]
    delivery_status: Mapped[str]
    delivered_at: Mapped[datetime | None]
    tags: Mapped[str]


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (UniqueConstraint("gateway", "payment_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    gateway: Mapped[str]
    payment_id: Mapped[str]
    order_id: Mapped[str] = mapped_column(index=True)
    amount: Mapped[int]
    status: Mapped[str]  # captured | failed
    method: Mapped[str]
    fee: Mapped[int]
    tax: Mapped[int]
    created_at: Mapped[datetime]
    source: Mapped[str]  # file | webhook | api


class Refund(Base):
    __tablename__ = "refunds"
    id: Mapped[int] = mapped_column(primary_key=True)
    refund_id: Mapped[str] = mapped_column(unique=True)
    gateway: Mapped[str]
    order_id: Mapped[str]
    payment_id: Mapped[str]
    amount: Mapped[int]
    status: Mapped[str]  # processed | failed
    created_at: Mapped[datetime]
    source: Mapped[str]


class Chargeback(Base):
    __tablename__ = "chargebacks"
    id: Mapped[int] = mapped_column(primary_key=True)
    dispute_id: Mapped[str] = mapped_column(unique=True)
    gateway: Mapped[str]
    payment_id: Mapped[str]
    amount: Mapped[int]
    reason: Mapped[str]
    status: Mapped[str]  # open | won | lost
    opened_at: Mapped[date]


class SettlementItem(Base):
    __tablename__ = "settlement_items"
    __table_args__ = (UniqueConstraint("gateway", "settlement_id", "item_type", "entity_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    gateway: Mapped[str]
    settlement_id: Mapped[str]
    item_type: Mapped[str]  # payment | refund | adjustment
    entity_id: Mapped[str]
    amount: Mapped[int]
    fee: Mapped[int]
    tax: Mapped[int]
    settled_on: Mapped[date]
    utr: Mapped[str]


class CodRemittance(Base):
    __tablename__ = "cod_remittances"
    __table_args__ = (UniqueConstraint("awb", "remittance_ref"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    courier: Mapped[str]
    awb: Mapped[str]
    order_id: Mapped[str]
    collected: Mapped[int]
    remitted: Mapped[int]
    remittance_ref: Mapped[str]
    remittance_date: Mapped[date]


class BankLine(Base):
    __tablename__ = "bank_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    date: Mapped[date]
    narration: Mapped[str]
    credit: Mapped[int]
    debit: Mapped[int]
    balance: Mapped[int]


class WebhookEvent(Base):
    __tablename__ = "webhook_events"
    event_id: Mapped[str] = mapped_column(primary_key=True)
    type: Mapped[str]
    payload: Mapped[dict] = mapped_column(JSON)
    received_at: Mapped[datetime] = mapped_column(default=now)


class Upload(Base):
    __tablename__ = "uploads"
    id: Mapped[int] = mapped_column(primary_key=True)
    filename: Mapped[str]
    kind: Mapped[str]
    inserted: Mapped[int]
    updated: Mapped[int]
    unchanged: Mapped[int]
    uploaded_at: Mapped[datetime] = mapped_column(default=now)


class ReconRun(Base):
    __tablename__ = "recon_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    month: Mapped[str] = mapped_column(index=True)  # YYYY-MM
    as_of: Mapped[date]
    totals: Mapped[dict] = mapped_column(JSON)
    notices: Mapped[list] = mapped_column(JSON)
    inputs: Mapped[str]  # what had been loaded when this run started
    created_at: Mapped[datetime] = mapped_column(default=now)


class ExceptionRow(Base):
    __tablename__ = "exceptions"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("recon_runs.id"), index=True)
    issue_type: Mapped[str]
    order_id: Mapped[str]
    payment_id: Mapped[str]
    amount: Mapped[int]
    explanation: Mapped[str] = mapped_column(Text)


class Decision(Base):
    """What finance decided about a problem. Rows are only ever added; the newest one counts."""
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    month: Mapped[str] = mapped_column(index=True)
    issue_type: Mapped[str]
    order_id: Mapped[str]
    payment_id: Mapped[str]
    status: Mapped[str]  # open | resolved
    note: Mapped[str] = mapped_column(Text)
    made_by: Mapped[str]
    made_at: Mapped[datetime] = mapped_column(default=now)


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    role: Mapped[str]  # viewer | finance | admin
    password_hash: Mapped[str]
    active: Mapped[bool] = mapped_column(default=True)
    from_server: Mapped[bool] = mapped_column(default=False)  # password comes from an environment variable
    created_at: Mapped[datetime] = mapped_column(default=now)


class Activity(Base):
    __tablename__ = "activity"
    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str]
    name: Mapped[str]
    action: Mapped[str]
    detail: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(default=now)


class Setting(Base):
    __tablename__ = "settings"
    name: Mapped[str] = mapped_column(primary_key=True)
    value: Mapped[int]
