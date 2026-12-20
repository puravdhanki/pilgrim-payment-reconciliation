"""Finding an order by the different things finance may have in hand."""
from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import make_engine
from app.ingest.service import ingest
from app.models import Base, CodRemittance, Order, Payment, Refund, SettlementItem
from app.search import PAGE, Filters, find_orders, is_exact_id, paise
from tests.conftest import FILES

MONTHS = ["2026-11"]


@pytest.fixture(scope="module")
def db():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        for f in FILES:
            ingest(s, f.name, f.read_bytes())
        s.commit()
        yield s
    engine.dispose()


def ids(db, q, by="any", **filters):
    return [o["order_id"] for o in find_orders(db, q, by, Filters(**filters), MONTHS)["orders"]]


@pytest.mark.parametrize("text,value", [("799.20", 79920), ("₹1,299.5", 129950), ("Rs. 10", 1000), ("INR 5", 500),
                                        ("PG1", None), ("1.234", None), ("", None), ("-5", None), ("²", None)])
def test_amounts(text, value):
    assert paise(text) == value


def test_by_whole_or_part_of_an_order_id(db):
    assert ids(db, "pg101344", "order") == ["PG101344"]
    assert "PG101344" in ids(db, "01344", "order")


def test_by_payment_refund_and_awb(db):
    p = db.scalar(select(Payment).where(Payment.order_id == "PG101344"))
    r = db.scalar(select(Refund).where(Refund.order_id.like("PG%")))
    c = db.scalar(select(CodRemittance))
    for q, by, order in ((p.payment_id, "payment", p.order_id), (r.refund_id, "payment", r.order_id), (c.awb, "awb", c.order_id)):
        assert ids(db, q, by) == [order]
        assert order in ids(db, q)  # "anything" finds it too


def test_by_email_and_amount(db):
    o = db.scalar(select(Order).where(Order.order_id == "PG101344"))
    assert "PG101344" in ids(db, o.customer_email.upper(), "email")
    found = find_orders(db, "₹3,237.30", "amount", Filters(), MONTHS)
    assert found["count"] and all(x["total"] == 323730 for x in found["orders"])


def test_by_bank_reference_finds_every_order_in_the_batch(db):
    item = db.scalar(select(SettlementItem).where(SettlementItem.item_type == "payment"))
    inside = set(db.scalars(select(SettlementItem.entity_id).where(SettlementItem.utr == item.utr)))
    expected = set(db.scalars(select(Payment.order_id).where(Payment.payment_id.in_(inside))))
    expected |= set(db.scalars(select(Refund.order_id).where(Refund.refund_id.in_(inside))))
    expected &= set(db.scalars(select(Order.order_id)))
    assert find_orders(db, item.utr, "transfer", Filters(), MONTHS)["count"] == len(expected)
    c = db.scalar(select(CodRemittance))
    assert c.order_id in {i for n in range(1, 10) for i in
                          [o["order_id"] for o in find_orders(db, c.remittance_ref, "transfer", Filters(), MONTHS, n)["orders"]]}


def test_filters(db):
    day = find_orders(db, "", "any", Filters(start=date(2026, 11, 5), end=date(2026, 11, 5)), MONTHS)
    from app.recon.ledger import ist_day
    assert day["count"] and all(ist_day(o["created_at"]) == date(2026, 11, 5) for o in day["orders"])
    cod = find_orders(db, "", "any", Filters(method="cod"), MONTHS)
    online = find_orders(db, "", "any", Filters(method="prepaid"), MONTHS)
    free = find_orders(db, "", "any", Filters(method="none"), MONTHS)
    assert cod["count"] + online["count"] + free["count"] == 5000
    wrong = find_orders(db, "", "any", Filters(problems=True), MONTHS)
    assert 0 < wrong["count"] < 51 and all(o["problems"] for o in wrong["orders"])


def test_pages_do_not_repeat_or_run_off_the_end(db):
    one, two = (ids_of(db, n) for n in (1, 2))
    assert len(one) == len(two) == PAGE and not set(one) & set(two)
    last = find_orders(db, "", "any", Filters(), MONTHS, 9999)
    assert last["page"] == last["pages"] == 200
    assert find_orders(db, "", "any", Filters(), MONTHS, -3)["page"] == 1


def ids_of(db, number):
    return [o["order_id"] for o in find_orders(db, "", "any", Filters(), MONTHS, number)["orders"]]


def test_wildcards_are_plain_text(db):
    assert ids(db, "%") == [] and ids(db, "PG_0") == []


def test_exact_ids_open_straight_away(db):
    assert is_exact_id(db, "pg101344") and is_exact_id(db, "1089658079")
    assert not is_exact_id(db, "PG1013") and not is_exact_id(db, "")
