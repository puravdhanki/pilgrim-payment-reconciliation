"""One shared finance password, remembered in a signed cookie."""
import hmac
import time
from collections import defaultdict

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

from app.config import required
from app.templating import render

router = APIRouter(include_in_schema=False)
COOKIE = "session"
MAX_AGE = 12 * 3600
MAX_FAILURES, WINDOW = 10, 300
MAX_FAILURES_OVERALL = 100  # a client can fake its address, so cap the total as well
failures: dict[str, list[float]] = defaultdict(list)  # address -> times of wrong passwords


class NotLoggedIn(Exception):
    pass


def signer() -> URLSafeTimedSerializer:
    return URLSafeTimedSerializer(required("SESSION_SECRET"), salt="login")


def require_login(request: Request) -> None:
    try:
        signer().loads(request.cookies.get(COOKIE, ""), max_age=MAX_AGE)
    except BadSignature:
        raise NotLoggedIn from None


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


@router.get("/login")
def login_page(request: Request):
    return render(request, "login.html")


@router.post("/login")
def login(request: Request, password: str = Form("")):
    address = address_of(request)
    mine, everyone = recent_failures(address)
    if mine >= MAX_FAILURES or everyone >= MAX_FAILURES_OVERALL:
        return render(request, "login.html", status_code=429,
                      error="Too many wrong passwords. Wait five minutes and try again.")
    if not hmac.compare_digest(password.encode(), required("APP_PASSWORD").encode()):
        failures[address].append(time.time())
        return render(request, "login.html", status_code=401, error="That password is not right.")
    response = RedirectResponse("/", 303)
    response.set_cookie(COOKIE, signer().dumps("finance"), max_age=MAX_AGE, httponly=True, samesite="lax",
                        secure=request.url.scheme == "https")
    return response


@router.post("/logout")
def logout():
    response = RedirectResponse("/login", 303)
    response.delete_cookie(COOKIE)
    return response
