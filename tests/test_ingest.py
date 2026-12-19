import pytest
from sqlalchemy import func, select

from app.ingest.parsers import ParseError
from app.ingest.service import ingest
from app.models import Order, Payment, SettlementItem
from tests.conftest import FILES

RZP = "id,order_receipt,amount,currency,status,method,fee,tax,created_at\n"
ROW = "pay_1,PG1,10000,INR,captured,upi,200,36,1793489711\n"


def count(session, model):
    return session.scalar(select(func.count()).select_from(model))


def test_loading_everything_twice_changes_nothing(session):
    for f in FILES:
        ingest(session, f.name, f.read_bytes())
    first = [count(session, m) for m in (Order, Payment, SettlementItem)]
    assert first[:2] == [5000, 3547]
    for f in FILES:
        result = ingest(session, f.name, f.read_bytes())
        assert (result.inserted, result.updated) == (0, 0)
    assert [count(session, m) for m in (Order, Payment, SettlementItem)] == first


def test_corrected_file_updates_the_row(session):
    ingest(session, "a.csv", (RZP + ROW).encode())
    result = ingest(session, "b.csv", (RZP + ROW.replace("10000", "12000")).encode())
    assert (result.inserted, result.updated) == (0, 1)
    assert session.scalar(select(Payment.amount)) == 12000


def test_bad_row_saves_nothing(session):
    with pytest.raises(ParseError) as e:
        ingest(session, "a.csv", (RZP + ROW + ROW.replace("pay_1", "pay_2").replace("10000", "x")).encode())
    assert e.value.line == 3
    assert count(session, Payment) == 0


def test_same_id_twice_with_different_values_is_refused(session):
    with pytest.raises(ParseError, match="pay_1"):
        ingest(session, "a.csv", (RZP + ROW + ROW.replace("10000", "12000")).encode())


def test_non_text_file_is_refused(session):
    with pytest.raises(ParseError):
        ingest(session, "a.xlsx", b"PK\x03\x04\xff\xfe\x00")


def test_file_overrides_webhook_value(session):
    from app.ingest.parsers import parse_file
    row = parse_file(RZP + ROW).rows[0] | {"source": "webhook", "fee": 0, "tax": 0}
    session.add(Payment(**row))
    session.commit()
    ingest(session, "a.csv", (RZP + ROW).encode())
    p = session.scalars(select(Payment)).one()
    assert (p.source, p.fee) == ("file", 200)
