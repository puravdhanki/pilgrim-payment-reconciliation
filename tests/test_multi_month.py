"""A second month loaded beside the first must not disturb it."""
from collections import Counter
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy.orm import Session

from app.db import make_engine
from app.ingest.service import ingest
from app.models import Base
from app.recon.engine import reconcile
from app.recon.ledger import ist_day
from app.recon.reused import separate
from app.recon.service import load_dataset
from app.recon.types import Dataset
from tests.conftest import FILES
from tests.test_november import EXPECTED

PARTS = [f for f in Dataset.__dataclass_fields__ if f != "limits"]
SHIFT = timedelta(days=-31)  # 1 November -> 1 October; the 31 October tail is empty


@pytest.fixture(scope="module")
def november():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        for f in FILES:
            ingest(s, f.name, f.read_bytes())
        yield load_dataset(s)
    engine.dispose()


def shifted(ds):
    """The same month of business a month earlier, with its own IDs."""
    def move(x, ids, times):
        new = {f: "B" + getattr(x, f) for f in ids if getattr(x, f)}
        new |= {f: getattr(x, f) + SHIFT for f in times if getattr(x, f)}
        return replace(x, **new)
    return Dataset(
        [move(o, ["order_id"], ["created_at", "delivered_at"]) for o in ds.orders],
        [move(p, ["payment_id", "order_id"], ["created_at"]) for p in ds.payments
         if ist_day(p.created_at).month == 11],  # the December tail would land inside October
        [move(r, ["refund_id", "payment_id", "order_id"], ["created_at"]) for r in ds.refunds],
        [move(c, ["dispute_id", "payment_id"], ["opened_at"]) for c in ds.chargebacks],
        [move(i, ["settlement_id", "entity_id", "utr"], ["settled_on"]) for i in ds.settlement_items],
        [move(c, ["awb", "order_id", "remittance_ref"], ["remittance_date"]) for c in ds.remittances],
        [replace(b, date=b.date + SHIFT, narration=b.narration.replace("/UTR", "/BUTR").replace("IMPS/", "IMPS/B"))
         for b in ds.bank_lines])


def counts(result):
    return Counter(i.issue_type for i in result.issues)


def test_another_month_alone(november):
    result = reconcile(shifted(november), "2026-10")
    assert counts(result) == {k: n for k, (n, _) in EXPECTED.items()}
    assert result.totals.difference == 0


def test_two_months_side_by_side(november):
    old = shifted(november)
    both = Dataset(*[getattr(old, f) + getattr(november, f) for f in PARTS])
    nov, octo = reconcile(both, "2026-11"), reconcile(both, "2026-10")
    assert counts(nov) == {k: n for k, (n, _) in EXPECTED.items()}
    assert nov.totals.difference == octo.totals.difference == 0
    assert not {i.order_id for i in octo.issues if i.order_id} & {i.order_id for i in nov.issues}
    # With another month of evidence, undelivered October cash is now overdue, nothing else changes.
    expected = {k: n for k, (n, _) in EXPECTED.items()}
    assert {k: n for k, n in counts(octo).items() if k != "COD_NOT_REMITTED"} \
        == {k: n for k, n in expected.items() if k != "COD_NOT_REMITTED"}


@pytest.mark.parametrize("missing", ["settlement_items", "remittances", "refunds", "bank_lines"])
def test_file_missing_for_the_new_month_is_a_notice(november, missing):
    """The other month's files must not make this month look complete."""
    old = shifted(november)  # October is complete; November lacks one file
    both = Dataset(*[getattr(old, f) + ([] if f == missing else getattr(november, f))
                     for f in PARTS])
    result = reconcile(both, "2026-11")
    extra = counts(result) - Counter({k: n for k, (n, _) in EXPECTED.items()})
    allowed = {"DUPLICATE_PAYMENT": 4} if missing == "refunds" else {}  # refunds unknown, so still open
    assert dict(extra) == allowed
    assert result.totals.difference == 0
    word = {"settlement_items": "settlement", "remittances": "COD", "refunds": "refund", "bank_lines": "bank"}[missing]
    assert any(word in n for n in result.notices), result.notices


def test_months_that_share_order_ids_get_the_same_answers(november):
    """Give October the very same order IDs as November. Nothing else about the answers may change."""
    def both(old):
        return Dataset(*[getattr(old, f) + getattr(november, f) for f in PARTS])

    def same_ids(rows):
        return [replace(x, order_id=x.order_id.removeprefix("B")) for x in rows]
    own = shifted(november)
    shared = replace(own, orders=same_ids(own.orders), payments=same_ids(own.payments), refunds=same_ids(own.refunds),
                     remittances=same_ids(own.remittances))
    for month in ("2026-10", "2026-11"):
        a, b = reconcile(both(own), month), reconcile(separate(both(shared)), month)
        assert a.totals == b.totals
        assert Counter((i.issue_type, i.order_id.removeprefix("B"), i.payment_id, i.amount) for i in a.issues) \
            == Counter((i.issue_type, i.order_id, i.payment_id, i.amount) for i in b.issues)
        assert not any("\x1f" in i.explanation + i.order_id for i in b.issues)
