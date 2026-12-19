from datetime import date, datetime, timezone

import pytest

from app.ingest.parsers import ParseError, detect_kind, parse_file, to_paise
from tests.conftest import FILES

UTC = timezone.utc
RZP = "id,order_receipt,amount,currency,status,method,fee,tax,created_at\n"
CF = ("cf_payment_id,order_id,payment_amount,payment_currency,payment_status,"
      "payment_group,payment_time,service_charge,service_tax\n")


def test_to_paise_is_exact():
    assert to_paise("3237.30") == 323730
    assert to_paise("0.29") == 29
    assert to_paise("") == 0


@pytest.mark.parametrize("bad", ["abc", "NaN", "Infinity", "1.005"])
def test_to_paise_rejects_bad_values(bad):
    with pytest.raises(ValueError):
        to_paise(bad)


def test_razorpay_amounts_are_already_paise_and_time_is_utc():
    row = parse_file(RZP + "pay_1,PG986829,64900,INR,captured,upi,1298,234,1793489711\n").rows[0]
    assert (row["amount"], row["fee"], row["tax"]) == (64900, 1298, 234)
    assert row["created_at"] == datetime(2026, 10, 31, 23, 35, 11, tzinfo=UTC)
    assert (row["gateway"], row["status"], row["source"]) == ("razorpay", "captured", "file")


def test_cashfree_rupees_and_ist_time():
    row = parse_file(CF + "99,PG1,3237.30,INR,SUCCESS,upi,01-11-2026 00:23:16,61.51,11.07\n").rows[0]
    assert row["amount"] == 323730
    assert row["created_at"] == datetime(2026, 10, 31, 18, 53, 16, tzinfo=UTC)
    assert row["status"] == "captured"


def test_cashfree_settlement_date_is_day_first():
    text = ("settlement_id,transfer_type,reference_id,amount,service_charge,service_tax,"
            "settlement_date,utr_no\n7,PAYMENT,99,10.00,1.00,0.18,02/11/2026,UTR1\n")
    row = parse_file(text).rows[0]
    assert row["settled_on"] == date(2026, 11, 2)
    assert row["item_type"] == "payment"


def test_every_supplied_file_is_recognised():
    kinds = {f.stem: parse_file(f.read_text(encoding="utf-8")).kind for f in FILES}
    assert len(kinds) == 9
    assert all(name == kind for name, kind in kinds.items())


def test_byte_order_mark_and_order_id_formatting_are_tolerated():
    row = parse_file("\ufeff" + RZP + "pay_1, pg1 ,100,INR,failed,upi,,,1793489711\n").rows[0]
    assert row["order_id"] == "PG1"


def test_unknown_header():
    with pytest.raises(ParseError):
        detect_kind(["foo", "bar"])


def test_renamed_column_is_named():
    with pytest.raises(ParseError) as e:
        parse_file(RZP.replace("fee", "charge") + "pay_1,PG1,100,INR,captured,upi,1,1,1793489711\n")
    assert e.value.column == "fee"


def test_bad_value_reports_line_and_column():
    good = "pay_1,PG1,100,INR,captured,upi,1,1,1793489711\n"
    with pytest.raises(ParseError) as e:
        parse_file(RZP + good + good.replace("pay_1", "pay_2").replace(",100,", ",oops,"))
    assert (e.value.line, e.value.column) == (3, "amount")
