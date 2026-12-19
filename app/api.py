"""JSON API. Amounts are rupees as text, so no client can round them."""
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import queries
from app.auth import require_login
from app.config import setting
from app.db import get_session
from app.ingest.parsers import ParseError
from app.ingest.service import MonthClash, ingest
from app.models import Base, ExceptionRow, Resolution
from app.razorpay_client import RazorpayClient, RazorpayError, sync_payments
from app.recon.ledger import IST
from app.recon.service import latest_run, months_with_orders, run_month, rupees, to_csv

router = APIRouter(prefix="/api", dependencies=[Depends(require_login)])
Db = Annotated[Session, Depends(get_session)]
Month = Annotated[str, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$", examples=["2026-11"])]
MAX_FILE = 4 * 1024 * 1024  # Vercel refuses requests over 4.5 MB
MONEY = {"amount", "total", "net", "fees", "collected", "remitted"}


def in_rupees(value):
    """Convert every money field in a nested result."""
    if isinstance(value, dict):
        return {k: rupees(v) if k in MONEY and isinstance(v, int) else in_rupees(v) for k, v in value.items()}
    return [in_rupees(v) for v in value] if isinstance(value, list) else value


def summary_of(session: Session, run) -> dict:
    found = queries.exceptions(session, run)
    return {"month": run.month, "as_of": run.as_of, "run_at": run.created_at,
            "totals": {k: rupees(v) for k, v in run.totals.items()}, "notices": run.notices,
            "exceptions": len(found), "open_exceptions": sum(e["status"] == "open" for e in found)}


@router.get("/months")
def months(session: Db) -> list[str]:
    return months_with_orders(session)


def is_orders_file(f: UploadFile) -> bool:
    start = f.file.read(1000)
    f.file.seek(0)
    return b"financial_status" in start


@router.post("/uploads")
def upload(files: list[UploadFile], session: Db):
    """Load any mix of the nine files. Each file succeeds or fails on its own."""
    results: dict[int, dict] = {}
    clash = False
    # Store orders go first: if they are refused, the files that belong with them must not load.
    for index, f in sorted(enumerate(files), key=lambda x: not is_orders_file(x[1])):
        name = f.filename or "file"
        if clash:
            results[index] = {"file": name, "ok": False, "error": "Skipped, because the store orders were refused."}
            continue
        try:
            data = f.file.read(MAX_FILE + 1)
            if len(data) > MAX_FILE:
                raise ParseError(0, "", "The file is larger than 4 MB.")
            r = ingest(session, name, data)
            results[index] = {"file": name, "ok": True, "kind": r.kind, "inserted": r.inserted, "updated": r.updated,
                              "unchanged": r.unchanged}
        except ParseError as e:
            session.rollback()
            clash = isinstance(e, MonthClash)
            results[index] = {"file": name, "ok": False, "error": str(e)}
    return {"files": [results[i] for i in range(len(files))], "months": months_with_orders(session)}


@router.post("/runs")
def run(month: Month, session: Db):
    run_month(session, month)
    return summary_of(session, latest_run(session, month))


@router.get("/summary")
def summary(month: Month, session: Db):
    return summary_of(session, queries.current_run(session, month))


@router.get("/exceptions")
def list_exceptions(month: Month, session: Db, type: str = ""):
    return in_rupees(queries.exceptions(session, queries.current_run(session, month), type))


@router.get("/exceptions.csv")
def export(month: Month, session: Db):
    run = queries.current_run(session, month)
    rows = session.scalars(select(ExceptionRow).where(ExceptionRow.run_id == run.id).order_by(ExceptionRow.id))
    return Response(to_csv(rows), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="exceptions-{month}.csv"'})


class Reset(BaseModel):
    confirm: Literal["DELETE"]


@router.post("/reset")
def reset(_: Reset, session: Db):
    """Delete everything loaded, for example before trying a separate set of files."""
    for table in reversed(Base.metadata.sorted_tables):
        session.execute(delete(table))
    session.commit()
    return {"status": "cleared"}


class Decision(BaseModel):
    status: Literal["open", "resolved"]
    note: str = Field("", max_length=500)


@router.patch("/exceptions/{exception_id}")
def decide(exception_id: int, decision: Decision, session: Db):
    e = session.get(ExceptionRow, exception_id)
    if e is None:
        raise HTTPException(404, "No such exception")
    key = {"issue_type": e.issue_type, "order_id": e.order_id, "payment_id": e.payment_id}
    found = session.scalar(select(Resolution).filter_by(**key))
    if found is None:
        found = Resolution(**key)
        session.add(found)
    found.status, found.note = decision.status, decision.note.strip()
    session.commit()
    return {"id": exception_id, "status": found.status, "note": found.note}


@router.get("/orders/{reference}/trail")
def order_trail(reference: str, session: Db):
    found = queries.trail(session, reference)
    if found is None:
        raise HTTPException(404, "No order or payment with that ID")
    return in_rupees(found)


@router.post("/sync/razorpay")
def sync(month: Month, session: Db):
    """Fetch the month's payments from the Razorpay API (test mode)."""
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=IST)
    end = (start + timedelta(days=32)).replace(day=1)
    try:
        client = RazorpayClient(setting("RAZORPAY_KEY_ID"), setting("RAZORPAY_KEY_SECRET"))
        return {"changed": sync_payments(session, client, start, end)}
    except RazorpayError as e:
        raise HTTPException(502, str(e)) from None
