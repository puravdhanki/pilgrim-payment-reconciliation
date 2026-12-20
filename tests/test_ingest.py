import pytest
from sqlalchemy import func, select

from app.ingest.parsers import ParseError
from app.ingest.service import ingest
from app.models import BankLine, Order, Payment, SettlementItem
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


# ---- found in review ----

BANK = "date,narration,credit,debit,balance\n"
ORDERS = ("order_id,created_at,customer_email,total,payment_method,gateway,financial_status,delivery_status,"
          "delivered_at,tags\n")
ITEMS = "settlement_id,type,entity_id,amount,fee,tax,settled_on,utr\n"


def bank_rows(session):
    return {(b.narration, b.credit, b.debit, b.balance) for b in session.scalars(select(BankLine))}


def test_corrected_bank_statement_replaces_the_old_lines(session):
    ingest(session, "b", (BANK + "01-Nov-2026,A,10,,110\n02-Nov-2026,B,,5,105\n03-Nov-2026,C,20,,125\n").encode())
    r = ingest(session, "b", (BANK + "01-Nov-2026,A,10,,110\n02-Nov-2026,B,,6,104\n03-Nov-2026,C,20,,124\n").encode())
    assert bank_rows(session) == {("A", 1000, 0, 11000), ("B", 0, 600, 10400), ("C", 2000, 0, 12400)}
    assert r.inserted == 1


def test_another_statement_for_overlapping_dates_is_added(session):
    ingest(session, "b", (BANK + "01-Dec-2026,A,10,,110\n02-Dec-2026,B,5,,115\n").encode())
    ingest(session, "c", (BANK + "01-Dec-2026,X,1,,501\n02-Dec-2026,Y,2,,503\n").encode())
    assert count(session, BankLine) == 4


def test_order_ids_reused_by_another_month_are_kept_apart(session):
    line = "PG1,2026-{}-05T10:00:00+05:30,a@example.com,100,prepaid,razorpay,paid,delivered,,\n"
    for month in ("11", "12", "12"):
        ingest(session, month, (ORDERS + line.format(month)).encode())
    assert sorted(session.scalars(select(Order.month))) == ["2026-11", "2026-12"]


def items(session):
    return set(session.scalars(select(SettlementItem.entity_id)))


def test_row_dropped_from_a_corrected_settlement_is_removed(session):
    row = "s1,payment,pay_{},1000,0,0,2026-11-05,UTR1\n"
    ingest(session, "a", (ITEMS + row.format(1) + row.format(2)).encode())
    r = ingest(session, "b", (ITEMS + row.format(1)).encode())
    assert items(session) == {"pay_1"} and r.updated == 1


def test_batch_split_between_two_files_keeps_both_halves(session):
    row = "s1,payment,pay_{},1000,0,0,2026-11-05,UTR1\n"
    ingest(session, "a", (ITEMS + row.format(1)).encode())
    ingest(session, "b", (ITEMS + row.format(2)).encode())
    assert items(session) == {"pay_1", "pay_2"}


def test_row_dropped_from_a_corrected_cod_file_is_removed(session):
    from app.models import CodRemittance
    head = "courier,awb,order_id,cod_collected,remitted_amount,remittance_ref,remittance_date\n"
    row = "Delhivery,AWB{},PG{},10,10,REM1,2026-11-05\n"
    ingest(session, "a", (head + row.format(1, 1) + row.format(2, 2)).encode())
    ingest(session, "b", (head + row.format(2, 2)).encode())
    assert session.scalars(select(CodRemittance.awb)).all() == ["AWB2"]


def test_repeated_settlement_lines_add_up(session):
    line = "s1,refund,rfnd_1,-1000,0,0,2026-11-05,UTR1\n"
    ingest(session, "s", (ITEMS + line + line).encode())
    assert session.scalars(select(SettlementItem)).one().amount == -2000


def test_old_mac_line_endings(session):
    assert ingest(session, "a", (RZP + ROW).replace("\n", "\r").encode()).inserted == 1


@pytest.mark.parametrize("bad", [ROW.replace("10000", "1" * 30), ROW.replace("upi", "x" * 200_000),
                                 ROW.replace("upi", "u\x00pi")])
def test_hostile_values_are_reported_not_crashed_on(session, bad):
    with pytest.raises(ParseError):
        ingest(session, "a", (RZP + bad).encode())


def test_month_without_chargebacks_is_valid(session):
    assert ingest(session, "c", b"dispute_id,gateway,payment_id,amount,reason,status,opened_at\n").inserted == 0


def test_webhook_landing_during_an_upload_is_retried(session, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    from app.ingest import service
    real, calls = service.upsert, []

    def racing(*args):
        calls.append(1)
        if len(calls) == 1:
            raise IntegrityError("insert", {}, Exception("duplicate key"))
        return real(*args)
    monkeypatch.setattr(service, "upsert", racing)
    assert ingest(session, "a", (RZP + ROW).encode()).inserted == 1
