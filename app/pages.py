"""HTML pages for the finance team."""
import re
from collections import defaultdict
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import queries
from app.accounts import ROLES
from app.auth import current_user, needs
from app.config import setting
from app.db import get_session
from app.models import Activity, Upload, User
from app.recon.catalog import CATALOG
from app.recon.ledger import IST
from app.recon.service import limits, months_with_orders
from app.templating import render

router = APIRouter(dependencies=[Depends(current_user)], include_in_schema=False)
Db = Annotated[Session, Depends(get_session)]

FILES = [  # kind, name, where finance gets it, what it proves
    ("store_orders", "Store orders", "Online store", "What was sold and how it was paid"),
    ("razorpay_payments", "Razorpay payments", "Razorpay dashboard", "Which customers paid"),
    ("cashfree_payments", "Cashfree payments", "Cashfree dashboard", "Which customers paid"),
    ("razorpay_settlements", "Razorpay settlements", "Razorpay dashboard", "What Razorpay sent, after its fees"),
    ("cashfree_settlements", "Cashfree settlements", "Cashfree dashboard", "What Cashfree sent, after its fees"),
    ("refunds", "Refunds", "Both gateways", "Whether customers got their money back"),
    ("chargebacks", "Chargebacks", "Both gateways", "Payments disputed with the customer's bank"),
    ("cod_remittances", "COD remittances", "Couriers", "Cash collected and passed on"),
    ("bank_statement", "Bank statement", "Company bank", "What really arrived"),
]
WORDS = [
    ("Gateway", "A company that takes online payments for the store. Here, Razorpay and Cashfree."),
    ("Settlement", "The daily batch of money a gateway sends to the bank, after its fees, refunds and chargebacks."),
    ("UTR", "The reference number of a bank transfer. It links a settlement to a line in the bank statement."),
    ("COD", "Cash on delivery. The courier collects the cash and sends it to the store later."),
    ("Remittance", "The batch of COD cash a courier sends to the bank."),
    ("AWB", "The courier's tracking number for a parcel."),
    ("Chargeback", "A customer asks their bank to reverse a payment, and the gateway takes the money back."),
    ("Webhook", "A message a gateway sends the moment something happens, so finance need not wait for a file."),
]


def month_name(month: str) -> str:
    return f"{datetime.strptime(month, '%Y-%m'):%B %Y}"


def choose(session: Session, month: str) -> tuple[str, list[tuple[str, str]]]:
    available = months_with_orders(session)
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month) or month not in available:
        month = available[0] if available else ""
    return month, [(m, month_name(m)) for m in available]


def money_bar(totals: dict) -> list[tuple[str, float, float]]:
    """(name, start, width) of each part of the expected money, in percent."""
    expected, at, parts = totals["expected"], 0.0, []
    if expected <= 0:
        return []
    for name, amount in (("received", totals["received"]), ("transit", totals["in_transit"])):
        width = min(max(amount / expected * 100, 0), 100 - at)
        parts.append((name, round(at, 3), round(width, 3)))
        at += width
    return [*parts, ("gap", round(at, 3), round(100 - at, 3))]


@router.get("/")
def overview(request: Request, session: Db, month: str = ""):
    month, months = choose(session, month)
    context = {"page": "overview", "month": month, "months": months, "webhooks": queries.webhook_status(session)}
    if month:
        run = queries.current_run(session, month)
        found = queries.exceptions(session, run)
        still_open = [e for e in found if e["status"] == "open"]
        groups = defaultdict(lambda: {"count": 0, "open": 0, "amount": 0})
        for e in found:
            g = groups[e["issue_type"]]
            g["count"] += 1
            g["amount"] += e["amount"]
            g["open"] += e["status"] == "open"
        context |= {"run": run, "t": run.totals, "month_name": month_name(month),
                    "open": still_open, "urgent": sum(e["urgent"] for e in still_open), "first": still_open[:3],
                    "gap": run.totals["expected"] - run.totals["received"] - run.totals["in_transit"],
                    "bar": money_bar(run.totals),
                    "groups": sorted(((CATALOG[k], k, g) for k, g in groups.items()), key=lambda x: -x[2]["amount"])}
    return render(request, "overview.html", **context)


@router.get("/exceptions")
def exceptions_page(request: Request, session: Db, month: str = "", type: str = "", status: str = ""):
    month, months = choose(session, month)
    rows, kinds = [], []
    if month:
        everything = queries.exceptions(session, queries.current_run(session, month))
        kinds = sorted({(e["label"], e["issue_type"]) for e in everything})
        rows = [e for e in everything if (not type or e["issue_type"] == type)
                and (status not in ("open", "resolved") or e["status"] == status)]
    return render(request, "exceptions.html", page="exceptions", month=month, months=months, rows=rows, kinds=kinds,
                  limits=limits(session),
                  type=type, status=status)


@router.get("/orders")
def orders_page(request: Request, session: Db, q: str = "", month: str = ""):
    trail = queries.trail(session, q, month) if q.strip() else None
    examples = []
    if not trail:
        latest, _ = choose(session, "")
        found = queries.exceptions(session, queries.current_run(session, latest)) if latest else []
        by_type = {e["issue_type"]: e for e in reversed(found) if e["order_id"]}  # the largest of each type
        examples = sorted(by_type.values(), key=lambda e: -e["amount"])[:4]
    return render(request, "orders.html", page="orders", q=q, trail=trail, examples=examples,
                  month_name=month_name)


@router.get("/guide")
def guide(request: Request, session: Db):
    return render(request, "guide.html", page="guide", catalog=CATALOG, words=WORDS,
                  limits=limits(session), roles=ROLES)


@router.get("/upload")
def upload_page(request: Request, session: Db):
    history = session.scalars(select(Upload).order_by(Upload.id.desc()).limit(20)).all()
    loaded = dict(session.execute(select(Upload.kind, func.max(Upload.uploaded_at)).group_by(Upload.kind)).tuples().all())
    return render(request, "upload.html", page="upload", history=history, files=FILES, loaded=loaded,
                  this_month=f"{datetime.now(IST):%Y-%m}", connected=bool(setting("RAZORPAY_KEY_ID")))


@router.get("/activity", dependencies=[Depends(needs("finance"))])
def activity_page(request: Request, session: Db):
    rows = session.scalars(select(Activity).order_by(Activity.id.desc()).limit(200)).all()
    return render(request, "activity.html", page="activity", rows=rows)


@router.get("/settings", dependencies=[Depends(needs("admin"))])
def settings_page(request: Request, session: Db):
    people = session.scalars(select(User).order_by(User.id)).all()
    return render(request, "settings.html", page="settings", people=people, roles=ROLES, limits=limits(session))
