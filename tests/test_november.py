"""The supplied month, end to end: files -> database -> engine -> CSV."""
import json
from collections import defaultdict

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import make_engine
from app.ingest.service import ingest
from app.models import Base, ExceptionRow, ReconRun
from app.recon.engine import reconcile
from app.recon.service import load_dataset, run_month, to_csv
from app.webhooks import apply_event
from tests.conftest import DATA, FILES

EXPECTED = {  # issue type: (count, paise)
    "SETTLEMENT_NOT_IN_BANK": (1, 7972043),
    "SETTLEMENT_SHORT_IN_BANK": (1, 25000),
    "COD_NOT_REMITTED": (10, 1013155),
    "PAYMENT_NOT_SETTLED": (7, 651885),
    "DUPLICATE_PAYMENT": (4, 626260),
    "PAYMENT_WITHOUT_ORDER": (6, 429300),
    "PAID_ORDER_PAYMENT_FAILED": (5, 410985),
    "CHARGEBACK_DEDUCTED": (3, 342100),
    "REFUND_FAILED": (4, 269370),
    "AMOUNT_MISMATCH": (5, 65000),
    "COD_SHORT_REMITTED": (5, 55000),
}


def load_webhooks(session):
    for i, line in enumerate((DATA / "webhook_events.jsonl").read_text(encoding="utf-8").splitlines()):
        e = json.loads(line)
        apply_event(session, {"id": f"e{i}", "type": e.pop("event"), "created_at": e.pop("at"), "data": e})
    session.commit()


@pytest.fixture(scope="module")
def loaded():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        for f in FILES:
            ingest(s, f.name, f.read_bytes())
        yield s
    engine.dispose()


def check(result):
    by_type = defaultdict(lambda: (0, 0))
    for i in result.issues:
        n, amount = by_type[i.issue_type]
        by_type[i.issue_type] = (n + 1, amount + i.amount)
    assert dict(by_type) == EXPECTED
    t = result.totals
    assert (t.expected, t.received, t.in_transit) == (536214986, 508472013, 18532735)
    assert (t.shortfalls, t.excess, t.unlinked, t.difference) == (10535168, 1324930, 0, 0)


def test_files_only(loaded):
    result = reconcile(load_dataset(loaded), "2026-11")
    check(result)
    assert any("22 paid orders" in n for n in result.notices)
    assert any("9 payments" in n for n in result.notices)


def test_known_traps_are_not_flagged(loaded):
    flagged = {i.order_id for i in reconcile(load_dataset(loaded), "2026-11").issues}
    assert not flagged & {"PG100140", "PG101358", "PG103869", "PG104092"}  # duplicates already refunded
    assert not flagged & {"PG101533", "PG104295"}                          # export gap
    assert not flagged & {"PG120841", "PG120053"}                          # December payments
    assert "PG104538" not in flagged                                       # won chargeback


def test_csv(loaded):
    run = run_month(loaded, "2026-11")
    rows = loaded.scalars(select(ExceptionRow).where(ExceptionRow.run_id == run)).all()
    lines = to_csv(rows).splitlines()
    assert lines[0] == "issue_type,order_id,payment_id,amount,explanation"
    assert len(lines) == 52
    assert lines[1].startswith("SETTLEMENT_NOT_IN_BANK,,setl_t7rhN3EfRde7,79720.43,")
    assert loaded.get(ReconRun, run).totals["difference"] == 0


def test_webhooks_link_the_export_gap(loaded):
    load_webhooks(loaded)
    result = reconcile(load_dataset(loaded), "2026-11")
    check(result)
    assert not any("outside the payment export" in n for n in result.notices)


def test_webhooks_before_files_give_the_same_answer(session):
    load_webhooks(session)
    nothing = reconcile(load_dataset(session), "2026-11")
    assert nothing.totals.received == 0 and nothing.issues == []
    for f in FILES:
        ingest(session, f.name, f.read_bytes())
    check(reconcile(load_dataset(session), "2026-11"))


def test_csv_cannot_carry_a_spreadsheet_formula():
    row = ExceptionRow(issue_type="X", order_id="=HYPERLINK(1)", payment_id="", amount=100, explanation="a")
    assert "\n'=HYPERLINK(1)," not in to_csv([row])
    assert ",'=HYPERLINK(1)," in to_csv([row])
