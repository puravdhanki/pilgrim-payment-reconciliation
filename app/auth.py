"""Logging in, and checking what the person may do. The session is a signed cookie."""
import hmac
import time
from collections import defaultdict
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy.orm import Session

from app import accounts
from app.config import required, setting
from app.db import get_session
from app.models import User
from app.templating import render

router = APIRouter(include_in_schema=False)
COOKIE = "session"
MAX_AGE = 12 * 3600
MAX_FAILURES, WINDOW = 10, 300
MAX_FAILURES_OVERALL = 100  # a client can fake its address, so cap the total as well
failures: dict[str, list[float]] = defaultdict(list)  # address -> times of wrong passwords


class NotLoggedIn(Exception):
    pass


class NotAllowed(Exception):
    """The person is logged in but their role does not cover this."""


def signer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(required("SESSION_SECRET"), salt="login")


def password_mark(user: User) -> str:
    """Changes with the password, so a new password ends the old sessions."""
    return user.password_hash[-12:]


def current_user(request: Request, session: Annotated[Session, Depends(get_session)]) -> User:
    """The account behind the cookie. Read every time, so a change of role takes effect at once."""
    try:
        saved = signer().loads(request.cookies.get(COOKIE, ""), max_age=MAX_AGE)
        user = session.get(User, saved["id"])
        valid = user and user.active and hmac.compare_digest(saved["mark"], password_mark(user))
    except (BadSignature, KeyError, TypeError):
        valid = False
    if not valid:
        raise NotLoggedIn
    request.state.user = user  # the page header shows it
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def needs(role: str):
    """A dependency that lets through this role and stronger ones."""
    def check(user: CurrentUser) -> User:
        if not accounts.allows(user.role, role):
            raise NotAllowed
        return user
    return check


def address_of(request: Request) -> str:
    # Vercel puts the visitor's address in this header.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "")


def recent_failures(address: str) -> tuple[int, int]:
    """(from this address, from everyone) within the window."""
    for a in list(failures):
        failures[a] = [t for t in failures[a] if time.time() - t < WINDOW]
        if not failures[a]:
            del failures[a]
    return len(failures.get(address, [])), sum(map(len, failures.values()))


def login_form(request: Request, status_code: int = 200, **context):
    # The data is made up and the shared login cannot delete it, so the page shows it to everyone.
    return render(request, "login.html", status_code=status_code, shared_name=accounts.SHARED,
                  shared_password=setting("SHARED_PASSWORD"), **context)


@router.get("/login")
def login_page(request: Request):
    return login_form(request)


@router.post("/login")
def login(request: Request, session: Annotated[Session, Depends(get_session)], username: str = Form(""),
          password: str = Form("")):
    address = address_of(request)
    mine, everyone = recent_failures(address)
    if mine >= MAX_FAILURES or everyone >= MAX_FAILURES_OVERALL:
        return login_form(request, 429, error="Too many wrong passwords. Wait five minutes and try again.")
    user = accounts.find(session, username, password)
    if user is None:
        failures[address].append(time.time())
        return login_form(request, 401, username=username[:80], error="That login ID and password do not match.")
    response = RedirectResponse("/overview", 303)
    response.set_cookie(COOKIE, signer().dumps({"id": user.id, "mark": password_mark(user)}), max_age=MAX_AGE,
                        httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse("/login", 303)
    response.delete_cookie(COOKIE)
    return response
