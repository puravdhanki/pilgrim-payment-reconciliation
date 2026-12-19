"""Application entry point: uvicorn app.main:app"""
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import webhooks
from app.db import get_engine
from app.models import Base


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(get_engine())
    yield


app = FastAPI(title="Payment reconciliation", lifespan=lifespan)
app.include_router(webhooks.router)


@app.get("/health")
def health():
    return {"status": "ok"}
