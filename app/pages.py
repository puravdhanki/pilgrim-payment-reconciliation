"""HTML pages for the finance team."""
import re
from collections import defaultdict
from datetime import date, datetime
from itertools import groupby
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import queries
from app.accounts import ROLES
from app.auth import current_user, needs
from app.config import setting
from app.db import get_session
from app.models import Activity, Upload, User
from app.recon.catalog import CATALOG
from app.recon.ledger import IST, ist_day
from app.recon.service import latest_run, limits, months_with_orders
from app.search import METHODS, WAYS, Filters, find_orders, is_exact_id
from app.templating import render

public = APIRouter(include_in_schema=False)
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


GATEWAYS = ("razorpay", "cashfree")
PROBLEM_GROUPS = [  # for the landing page: who to speak to, and the problems that need them
    ("Bank transfers", "SETTLEMENT_NOT_IN_BANK SETTLEMENT_SHORT_IN_BANK SETTLEMENT_EXCESS_IN_BANK REMITTANCE_NOT_IN_BANK "
                       "REMITTANCE_SHORT_IN_BANK REMITTANCE_EXCESS_IN_BANK UNMATCHED_BANK_CREDIT"),
    ("Customers", "DUPLICATE_PAYMENT PAYMENT_WITHOUT_ORDER REFUND_FAILED REFUND_NOT_FOUND REFUND_EXCEEDS_PAYMENT"),
    ("Payment gateways", "PAYMENT_NOT_SETTLED CHARGEBACK_DEDUCTED SETTLEMENT_DEDUCTION_MISMATCH UNKNOWN_DEDUCTION"),
    ("Couriers", "COD_NOT_REMITTED COD_SHORT_REMITTED COD_EXCESS_REMITTED"),
    ("Store orders", "PAID_ORDER_PAYMENT_FAILED PAID_ORDER_NO_PAYMENT AMOUNT_MISMATCH PAID_ORDER_STILL_PENDING"),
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


def show(request: Request, session: Session, template: str, **context):
    """Render a page inside the app, with the number of open problems in the menu."""
    months = months_with_orders(session)
    run = latest_run(session, months[0]) if months else None
    waiting = sum(e["status"] == "open" for e in queries.exceptions(session, run)) if run else 0
    return render(request, template, waiting=waiting, **context)


@public.get("/")
def landing(request: Request, session: Db):
    """Open to everyone: what the app does, how to use it and what the words mean."""
    groups = [(name, [(key, CATALOG[key]) for key in keys.split()]) for name, keys in PROBLEM_GROUPS]
    return render(request, "landing.html", groups=groups, words=WORDS, limits=limits(session), roles=ROLES)


@public.get("/guide")
def guide():
    return RedirectResponse("/", 301)  # the landing page replaced the guide


@router.get("/overview")
def overview(request: Request, session: Db, month: str = ""):
    month, months = choose(session, month)
    context = {"page": "overview", "month": month, "months": months, "webhooks": queries.webhook_status(session)}
    if month:
        run = queries.current_run(session, month)
        found = queries.exceptions(session, run)
        still_open = [e for e in found if e["status"] == "open"]
        first = {}  # the most pressing problem of each type; the list is already in that order
        for e in still_open:
            first.setdefault(e["issue_type"], e)
        groups = defaultdict(lambda: {"count": 0, "open": 0, "waiting": 0})
        for e in found:
            g = groups[e["issue_type"]]
            g["count"] += 1
            if e["status"] == "open":
                g["open"] += 1
                g["waiting"] += e["amount"]
        context |= {"run": run, "t": run.totals, "month_name": month_name(month),
                    "open": still_open, "urgent": sum(e["urgent"] for e in still_open),
                    "first": list(first.values())[:4],
                    "gap": run.totals["expected"] - run.totals["received"] - run.totals["in_transit"],
                    "bar": money_bar(run.totals),
                    "groups": sorted(((CATALOG[k], k, g) for k, g in groups.items()), key=lambda x: -x[2]["waiting"])}
    return show(request, session, "overview.html", **context)


@router.get("/exceptions")
def exceptions_page(request: Request, session: Db, month: str = "", type: str = "", status: str = "open"):
    month, months = choose(session, month)
    rows, kinds, counts = [], [], {}
    if month:
        everything = queries.exceptions(session, queries.current_run(session, month))
        kinds = sorted({(e["label"], e["issue_type"]) for e in everything})
        of_type = [e for e in everything if not type or e["issue_type"] == type]
        waiting = sum(e["status"] == "open" for e in of_type)
        counts = {"open": waiting, "resolved": len(of_type) - waiting, "all": len(of_type)}
        rows = [e for e in of_type if status not in ("open", "resolved") or e["status"] == status]
    pressing = lambda e: e["urgent"] and e["status"] == "open"
    urgent, rest = [e for e in rows if pressing(e)], [e for e in rows if not pressing(e)]
    sets = [(name, part) for name, part in (("Urgent", urgent), ("Everything else" if urgent else "", rest)) if part]
    return show(request, session, "exceptions.html", page="exceptions", month=month, months=months, sets=sets, kinds=kinds,
                limits=limits(session), counts=counts, catalog=CATALOG, type=type, status=status)


def day_or_none(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


@router.get("/orders")
def orders_page(request: Request, session: Db, q: str = "", by: str = "any", month: str = "", start: str = "",
                end: str = "", method: str = "", gateway: str = "", problems: bool = False, page: int = 1):
    q, by = q.strip()[:100], by if by in WAYS else "any"
    months = months_with_orders(session)
    filters = Filters(month if month in months else "", day_or_none(start), day_or_none(end),
                      method if method in METHODS else "", gateway if gateway in GATEWAYS else "", problems)
    trail, found, examples = None, None, []
    if by in ("any", "order", "payment") and is_exact_id(session, q):
        trail = queries.trail(session, q, month)
    if trail is None:
        found = find_orders(session, q, by, filters, months, page)
        if q and found["count"] == 1:
            only = found["orders"][0]
            trail = queries.trail(session, only["order_id"], only["month"])
        elif not q and not filters.used() and months:
            rows = queries.exceptions(session, queries.current_run(session, months[0]))
            by_type = {e["issue_type"]: e for e in reversed(rows) if e["order_id"]}  # the largest of each type
            examples = sorted(by_type.values(), key=lambda e: -e["amount"])[:4]

    def page_link(number: int) -> str:
        chosen = {"q": q, "by": by, "month": filters.month, "start": filters.start, "end": filters.end,
                  "method": filters.method, "gateway": filters.gateway, "problems": "true" if problems else "",
                  "page": number}
        return "/orders?" + urlencode({k: v for k, v in chosen.items() if v})

    return show(request, session, "orders.html", page="orders", q=q, by=by, ways=WAYS, filters=filters,
                methods=METHODS, gateways=GATEWAYS, months=[(m, month_name(m)) for m in months], trail=trail,
                found=found, examples=examples, page_link=page_link, month_name=month_name)


@router.get("/upload")
def upload_page(request: Request, session: Db):
    history = session.scalars(select(Upload).order_by(Upload.id.desc()).limit(20)).all()
    loaded = dict(session.execute(select(Upload.kind, func.max(Upload.uploaded_at)).group_by(Upload.kind)).tuples().all())
    return show(request, session, "upload.html", page="upload", history=history, files=FILES, loaded=loaded,
                ready=sum(kind in loaded for kind, *_ in FILES),
                  this_month=f"{datetime.now(IST):%Y-%m}", connected=bool(setting("RAZORPAY_KEY_ID")))


@router.get("/activity", dependencies=[Depends(needs("finance"))])
def activity_page(request: Request, session: Db):
    rows = session.scalars(select(Activity).order_by(Activity.id.desc()).limit(200)).all()
    days = [(day, list(changes)) for day, changes in groupby(rows, lambda a: ist_day(a.at))]
    return show(request, session, "activity.html", page="activity", days=days)


@router.get("/settings", dependencies=[Depends(needs("admin"))])
def settings_page(request: Request, session: Db):
    people = session.scalars(select(User).order_by(User.id)).all()
    return show(request, session, "settings.html", page="settings", people=people, roles=ROLES, limits=limits(session))
