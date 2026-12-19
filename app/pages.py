"""HTML pages for the finance team."""
import re
from collections import defaultdict
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import queries
from app.auth import require_login
from app.config import setting
from app.db import get_session
from app.models import Upload
from app.recon.catalog import CATALOG
from app.recon.ledger import IST
from app.recon.service import months_with_orders
from app.templating import render

router = APIRouter(dependencies=[Depends(require_login)], include_in_schema=False)
Db = Annotated[Session, Depends(get_session)]


def month_name(month: str) -> str:
    return f"{datetime.strptime(month, '%Y-%m'):%B %Y}"


def choose(session: Session, month: str) -> tuple[str, list[tuple[str, str]]]:
    available = months_with_orders(session)
    if not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", month) or month not in available:
        month = available[0] if available else ""
    return month, [(m, month_name(m)) for m in available]


@router.get("/")
def overview(request: Request, session: Db, month: str = ""):
    month, months = choose(session, month)
    context = {"page": "overview", "month": month, "months": months, "webhooks": queries.webhook_status(session)}
    if month:
        run = queries.current_run(session, month)
        found = queries.exceptions(session, run)
        groups = defaultdict(lambda: {"count": 0, "open": 0, "amount": 0})
        for e in found:
            g = groups[e["issue_type"]]
            g["count"] += 1
            g["amount"] += e["amount"]
            g["open"] += e["status"] == "open"
        context |= {"run": run, "t": run.totals, "month_name": month_name(month),
                    "open": [e for e in found if e["status"] == "open"],
                    "groups": sorted(((CATALOG[k], k, g) for k, g in groups.items()), key=lambda x: -x[2]["amount"])}
    return render(request, "overview.html", **context)


@router.get("/exceptions")
def exceptions_page(request: Request, session: Db, month: str = "", type: str = ""):
    month, months = choose(session, month)
    rows, kinds = [], []
    if month:
        everything = queries.exceptions(session, queries.current_run(session, month))
        kinds = sorted({(e["label"], e["issue_type"]) for e in everything})
        rows = [e for e in everything if not type or e["issue_type"] == type]
    return render(request, "exceptions.html", page="exceptions", month=month, months=months, rows=rows, kinds=kinds,
                  type=type)


@router.get("/orders")
def orders_page(request: Request, session: Db, q: str = ""):
    return render(request, "orders.html", page="orders", q=q, trail=queries.trail(session, q) if q.strip() else None)


@router.get("/upload")
def upload_page(request: Request, session: Db):
    history = session.scalars(select(Upload).order_by(Upload.id.desc()).limit(20)).all()
    return render(request, "upload.html", page="upload", history=history,
                  this_month=f"{datetime.now(IST):%Y-%m}", connected=bool(setting("RAZORPAY_KEY_ID")))
