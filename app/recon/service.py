"""Connects the engine to the database: load rows, run a month, save the result."""
import csv
import io
from dataclasses import asdict, fields
from decimal import Decimal

from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from app import models
from app.recon import types
from app.recon.engine import reconcile
from app.recon.reused import separate

SOURCES = {
    "orders": (types.Order, models.Order),
    "payments": (types.Payment, models.Payment),
    "refunds": (types.Refund, models.Refund),
    "chargebacks": (types.Chargeback, models.Chargeback),
    "settlement_items": (types.SettlementItem, models.SettlementItem),
    "remittances": (types.CodRemittance, models.CodRemittance),
    "bank_lines": (types.BankLine, models.BankLine),
}


def load_dataset(session: Session) -> types.Dataset:
    """All months are loaded: a late settlement or repayment can arrive in a later file."""
    lists = {}
    for name, (kind, model) in SOURCES.items():
        columns = [getattr(model, f.name) for f in fields(kind)]
        lists[name] = [kind(*row) for row in session.execute(select(*columns).order_by(model.id))]
    return separate(types.Dataset(**lists, limits=limits(session)))


def limits(session: Session) -> types.Limits:
    return types.Limits(**{s.name: s.value for s in session.scalars(select(models.Setting))})


def inputs_loaded(session: Session) -> str:
    """Changes whenever a file, an API fetch, a webhook or a day limit has been saved."""
    uploads = session.scalar(select(func.max(models.Upload.id))) or 0
    events = session.scalar(select(func.count()).select_from(models.WebhookEvent))
    days = limits(session)
    return f"{uploads}:{events}:{days.gateway_days}:{days.cod_days}"


def run_month(session: Session, month: str) -> int:
    """Reconcile and keep the result, so finance can see how a month looked on a given day."""
    inputs = inputs_loaded(session)  # read first: anything saved from here on triggers another run
    result = reconcile(load_dataset(session), month)
    t = result.totals
    run = models.ReconRun(month=month, as_of=result.as_of, notices=result.notices, inputs=inputs,
                          totals=asdict(t) | {"expected": t.expected, "difference": t.difference})
    session.add(run)
    session.flush()
    if result.issues:
        session.execute(insert(models.ExceptionRow), [
            {"run_id": run.id, "issue_type": i.issue_type, "order_id": i.order_id,
             "payment_id": i.payment_id, "amount": i.amount, "explanation": i.explanation}
            for i in result.issues])
    session.commit()
    return run.id


def latest_run(session: Session, month: str) -> models.ReconRun | None:
    return session.scalar(select(models.ReconRun).where(models.ReconRun.month == month)
                          .order_by(models.ReconRun.id.desc()).limit(1))


def months_with_orders(session: Session) -> list[str]:
    return list(session.scalars(select(models.Order.month).distinct().order_by(models.Order.month.desc())))


def rupees(paise: int) -> str:
    return f"{Decimal(paise) / 100:.2f}"


def safe_cell(value: str) -> str:
    """Stop a spreadsheet from running a cell that starts like a formula."""
    return "'" + value if value[:1] in ("=", "+", "-", "@", "\t", "\r") else value


def to_csv(rows) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["issue_type", "order_id", "payment_id", "amount", "explanation"])
    for r in rows:
        writer.writerow([r.issue_type, safe_cell(r.order_id), safe_cell(r.payment_id), rupees(r.amount),
                         safe_cell(r.explanation)])
    return out.getvalue()
