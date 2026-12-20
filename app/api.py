"""JSON API. Amounts are rupees as text, so no client can round them."""
from datetime import datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app import queries
from app.accounts import hash_password, record
from app.auth import current_user, needs
from app.config import setting
from app.db import get_session
from app.ingest.parsers import ParseError
from app.ingest.service import ingest
from app.models import Base, Decision, ExceptionRow, ReconRun, Setting, User
from app.razorpay_client import RazorpayClient, RazorpayError, sync_payments
from app.recon.catalog import CATALOG
from app.recon.ledger import IST
from app.recon.service import latest_run, months_with_orders, run_month, rupees, to_csv
from app.search import Filters, find_orders

router = APIRouter(prefix="/api", dependencies=[Depends(current_user)])
Db = Annotated[Session, Depends(get_session)]
Month = Annotated[str, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$", examples=["2026-11"])]
Finance = Annotated[User, Depends(needs("finance"))]
Admin = Annotated[User, Depends(needs("admin"))]
Role = Literal["viewer", "finance", "admin"]
Password = Annotated[str, Field(min_length=10, max_length=200)]
KEPT_ON_RESET = {"users", "settings", "activity"}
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


@router.post("/uploads")
def upload(files: list[UploadFile], session: Db, user: Finance):
    """Load any mix of the nine files. Each file succeeds or fails on its own."""
    results = []
    for f in files:
        name = f.filename or "file"
        try:
            data = f.file.read(MAX_FILE + 1)
            if len(data) > MAX_FILE:
                raise ParseError(0, "", "The file is larger than 4 MB.")
            r = ingest(session, name, data)
            record(session, user, "Uploaded a file", f"{name}: {r.inserted} new, {r.updated} changed")
            session.commit()
            results.append({"file": name, "ok": True, "kind": r.kind, "inserted": r.inserted, "updated": r.updated,
                            "unchanged": r.unchanged})
        except ParseError as e:
            session.rollback()
            results.append({"file": name, "ok": False, "error": str(e)})
    return {"files": results, "months": months_with_orders(session)}


@router.post("/runs")
def run(month: Month, session: Db, _: Finance):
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
def reset(_: Reset, session: Db, user: Admin):
    """Delete everything loaded and every result. Logins, limits and the activity list stay."""
    for table in reversed(Base.metadata.sorted_tables):
        if table.name not in KEPT_ON_RESET:
            session.execute(delete(table))
    record(session, user, "Cleared all data")
    session.commit()
    return {"status": "cleared"}


def unfinished(note: str) -> str:
    """Why a note is not enough to resolve a problem, or nothing if it is fine."""
    if len(note) < 5:
        return "Write what was done before you resolve this problem."
    if len(note.split()) < 2:
        return "Write a few words, so the next person understands what was done."
    if note.endswith(":"):
        return "Finish the note: add the reference or the reason at the end."
    return ""


class NewDecision(BaseModel):
    status: Literal["open", "resolved"]
    note: str = Field("", max_length=500)


@router.patch("/exceptions/{exception_id}")
def decide(exception_id: int, decision: NewDecision, session: Db, user: Finance):
    e = session.get(ExceptionRow, exception_id)
    if e is None:
        raise HTTPException(404, "No such exception")
    note = decision.note.strip()
    if decision.status == "resolved" and (reason := unfinished(note)):
        raise HTTPException(422, reason)
    session.add(Decision(month=session.get(ReconRun, e.run_id).month, issue_type=e.issue_type, order_id=e.order_id,
                         payment_id=e.payment_id, status=decision.status, note=note, made_by=user.name))
    record(session, user, "Resolved a problem" if decision.status == "resolved" else "Reopened a problem",
           " ".join(filter(None, (CATALOG[e.issue_type].label, e.order_id or e.payment_id))) + (f": {note}" if note else ""))
    session.commit()
    return {"id": exception_id, "status": decision.status, "note": note, "by": user.name}


class NewAccount(BaseModel):
    username: str = Field(pattern=r"^[a-z0-9][a-z0-9._@+-]{2,59}$")
    name: str = Field(min_length=1, max_length=60)
    role: Role
    password: Password


class AccountChange(BaseModel):
    role: Role | None = None
    active: bool | None = None
    password: Password | None = None


@router.post("/accounts", status_code=201)
def add_account(new: NewAccount, session: Db, user: Admin):
    if session.scalar(select(User).where(User.username == new.username)):
        raise HTTPException(409, f"The login ID {new.username} is already taken.")
    made = User(username=new.username, name=new.name.strip() or new.username, role=new.role,
                password_hash=hash_password(new.password))
    session.add(made)
    record(session, user, "Added a login", f"{new.username} as {new.role}")
    session.commit()
    return {"id": made.id, "username": made.username, "role": made.role}


@router.patch("/accounts/{account_id}")
def change_account(account_id: int, change: AccountChange, session: Db, user: Admin):
    found = session.get(User, account_id)
    if found is None:
        raise HTTPException(404, "No such login")
    if found.from_server:
        raise HTTPException(400, "This login is set on the server and cannot be changed here.")
    done = []
    if change.role is not None and change.role != found.role:
        found.role = change.role
        done.append(f"role {change.role}")
    if change.active is not None and change.active != found.active:
        found.active = change.active
        done.append("turned on" if change.active else "turned off")
    if change.password is not None:
        found.password_hash = hash_password(change.password)
        done.append("new password")
    if done:
        record(session, user, "Changed a login", f"{found.username}: {', '.join(done)}")
    session.commit()
    return {"id": found.id, "username": found.username, "role": found.role, "active": found.active}


class NewLimits(BaseModel):
    gateway_days: int = Field(ge=1, le=30)
    cod_days: int = Field(ge=1, le=60)
    urgent_rupees: int = Field(ge=1, le=10_000_000)


@router.put("/limits")
def change_limits(new: NewLimits, session: Db, user: Admin):
    """Days before money counts as late. Every month is worked out again with the new limits."""
    for name, value in (("gateway_days", new.gateway_days), ("cod_days", new.cod_days),
                        ("urgent_amount", new.urgent_rupees * 100)):
        session.merge(Setting(name=name, value=value))
    record(session, user, "Changed the limits", f"gateway {new.gateway_days} days, courier {new.cod_days} days, "
                                                f"urgent from Rs {new.urgent_rupees}")
    session.commit()
    return new


@router.get("/orders")
def list_orders(session: Db, q: Annotated[str, Query(max_length=100)] = "", by: str = "any", page: int = 1):
    """Search by order, payment, refund, email, amount, AWB, settlement or bank reference."""
    return in_rupees(find_orders(session, q, by, Filters(), months_with_orders(session), page))


@router.get("/orders/{reference}/trail")
def order_trail(reference: str, session: Db, month: str = ""):
    found = queries.trail(session, reference, month)
    if found is None:
        raise HTTPException(404, "No order or payment with that ID")
    return in_rupees(found)


@router.post("/sync/razorpay")
def sync(month: Month, session: Db, user: Finance):
    """Fetch the month's payments from the Razorpay API (test mode)."""
    start = datetime.strptime(month, "%Y-%m").replace(tzinfo=IST)
    end = (start + timedelta(days=32)).replace(day=1)
    try:
        client = RazorpayClient(setting("RAZORPAY_KEY_ID"), setting("RAZORPAY_KEY_SECRET"))
        changed = sync_payments(session, client, start, end)
        record(session, user, "Fetched from Razorpay", f"{month}: {changed} payments changed")
        session.commit()
        return {"changed": changed}
    except RazorpayError as e:
        raise HTTPException(502, str(e)) from None
