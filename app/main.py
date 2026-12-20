"""Application entry point: uvicorn app.main:app"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from app import api, auth, pages, webhooks
from app.accounts import DEMO, ensure_server_accounts
from app.config import required
from app.db import create_tables, get_engine
from app.templating import render


@asynccontextmanager
async def lifespan(_: FastAPI):
    for name in ("WEBHOOK_SECRET", "APP_PASSWORD", "SESSION_SECRET"):
        required(name)  # refuse to start half-configured
    create_tables(get_engine())
    with Session(get_engine()) as session:
        ensure_server_accounts(session)
    yield


app = FastAPI(title="Payment reconciliation", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
for module in (webhooks, auth, api, pages):
    app.include_router(module.router)


@app.exception_handler(auth.NotLoggedIn)
def not_logged_in(request: Request, _):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "Log in first"}, 401)
    return RedirectResponse("/login", 303)


@app.exception_handler(auth.NotAllowed)
def not_allowed(request: Request, _):
    role = request.state.user.role
    text = ("The demo login can look at everything but cannot change it." if request.state.user.username == DEMO
            else f"Your role ({role}) does not allow this. Ask an admin.")
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": text}, 403)
    return render(request, "not_allowed.html", status_code=403, text=text)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    if request.url.path not in ("/docs", "/redoc"):  # the API docs page loads its own scripts
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'"
    return response


@app.get("/health")
def health():
    return {"status": "ok"}
