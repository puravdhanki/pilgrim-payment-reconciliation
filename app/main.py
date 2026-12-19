"""Application entry point: uvicorn app.main:app"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app import api, auth, pages, webhooks
from app.config import required
from app.db import get_engine
from app.models import Base


@asynccontextmanager
async def lifespan(_: FastAPI):
    for name in ("WEBHOOK_SECRET", "APP_PASSWORD", "SESSION_SECRET"):
        required(name)  # refuse to start half-configured
    Base.metadata.create_all(get_engine())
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
