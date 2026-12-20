"""Jinja setup and the display filters pages share."""
import hashlib
from functools import lru_cache
from pathlib import Path

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.accounts import allows
from app.recon.ledger import IST

templates = Jinja2Templates(Path(__file__).parent / "templates")


def inr(paise: int) -> str:
    """Indian digit grouping: 536214986 -> ₹53,62,149.86"""
    sign, paise = ("-" if paise < 0 else ""), abs(paise)
    whole, rest = str(paise // 100), paise % 100
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return f"{sign}₹{','.join([*groups, tail])}.{rest:02d}"


def ist(t) -> str:
    local = t.astimezone(IST)
    return f"{local.day} {local:%b %Y, %H:%M}"


def day(d) -> str:
    return f"{d.day} {d:%b %Y}"


@lru_cache
def asset(name: str) -> str:
    """A static file's address with a mark of its content, so browsers fetch it again after a change."""
    content = (Path(__file__).parent / "static" / name).read_bytes()
    return f"/static/{name}?v={hashlib.sha256(content).hexdigest()[:10]}"


templates.env.globals["asset"] = asset
templates.env.filters |= {"inr": inr, "ist": ist, "day": day}


def render(request: Request, name: str, status_code: int = 200, **context):
    user = getattr(request.state, "user", None)
    context |= {"user": user, "may": lambda role: user is not None and allows(user.role, role)}
    return templates.TemplateResponse(request, name, context, status_code=status_code)
