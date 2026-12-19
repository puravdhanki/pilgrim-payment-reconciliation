from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from app.db import make_engine
from app.models import Base

DATA = Path(__file__).parent.parent / "02-pack/02-payment-reconciliation/data"
FILES = sorted(DATA.glob("*.csv"))


@pytest.fixture
def engine():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine):
    with Session(engine) as s:
        yield s
