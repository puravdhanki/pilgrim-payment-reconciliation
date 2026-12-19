"""Each rule: one case it must catch and a lookalike it must not."""
from datetime import date

from app.recon.engine import reconcile
from app.recon.types import BankLine
from tests.recon_helpers import (at, credit, data, dispute, end_of_statement, item, order, payment, refund,
                                 remit)

NET = 10000 - 236


def run(d, month="2026-11"):
    r = reconcile(d, month)
    assert r.totals.difference == 0, r.totals
    assert all(i.amount > 0 for i in r.issues)
    return r


def found(d, month="2026-11"):
    return [(i.issue_type, i.order_id, i.payment_id, i.amount) for i in run(d, month).issues]


def healthy(**extra):
    base = dict(orders=[order()], payments=[payment()], items=[item()], bank=[credit(NET)])
    return data(**(base | extra))


def test_healthy_order_has_no_issues():
    r = run(healthy())
    assert r.issues == []
    assert (r.totals.expected, r.totals.received) == (NET, NET)


def test_paid_order_whose_payment_failed():
    d = healthy(payments=[payment(status="failed")], items=[], bank=[])
    assert found(d) == [("PAID_ORDER_PAYMENT_FAILED", "PG1", "pay_1", 10000)]


def test_failed_attempt_then_capture_is_fine():
    assert found(healthy(payments=[payment("pay_0", status="failed", hour=11), payment()])) == []


def test_unpaid_order_with_failed_payment_is_fine():
    assert found(data([order(status="pending")], [payment(status="failed")])) == []


def test_paid_order_without_any_payment():
    d = healthy(orders=[order(), order("PG2")])
    assert found(d) == [("PAID_ORDER_NO_PAYMENT", "PG2", "", 10000)]


def test_replacement_order_owes_nothing():
    assert found(healthy(orders=[order(), order("PG2", total=0, method="none")])) == []


TWICE = dict(payments=[payment(), payment("pay_2", hour=13)], items=[item(), item("pay_2")])


def test_duplicate_payment():
    assert found(healthy(**TWICE, bank=[credit(2 * NET)])) == [("DUPLICATE_PAYMENT", "PG1", "pay_2", 10000)]


def test_refunded_duplicate_is_fine():
    d = healthy(payments=TWICE["payments"], refunds=[refund(payment_id="pay_2")],
                items=[*TWICE["items"], item("rfnd_1", -10000, "refund", 11, batch="b2")],
                bank=[credit(2 * NET), credit(-10000, "UTR_b2", 11)])
    assert "DUPLICATE_PAYMENT" not in [i[0] for i in found(d)]


def test_duplicate_whose_refund_failed_is_reported_once():
    d = healthy(**TWICE, refunds=[refund(payment_id="pay_2", status="failed")], bank=[credit(2 * NET)])
    assert found(d) == [("REFUND_FAILED", "PG1", "pay_2", 10000)]


def test_payment_without_order():
    d = healthy(payments=[payment(), payment("pay_9", "PG9")], items=[item(), item("pay_9")],
                bank=[credit(2 * NET)])
    assert found(d) == [("PAYMENT_WITHOUT_ORDER", "PG9", "pay_9", 10000)]


def test_next_month_payment_is_not_this_months_problem():
    d = healthy(payments=[payment(), payment("pay_9", "PG9", day=1, month=12, hour=2)])
    assert found(d) == []


def test_payment_not_settled():
    assert found(healthy(items=[item("pay_0", batch="b0")], payments=[payment(), payment("pay_0", "PG0")],
                         orders=[order(), order("PG0")], bank=[credit(NET, "UTR_b0")])) \
        == [("PAYMENT_NOT_SETTLED", "PG1", "pay_1", 10000)]


def test_recent_unsettled_payment_is_in_transit():
    d = data([order(), order("PG0", day=1)], [payment(), payment("pay_0", "PG0", day=1)],
             items=[item("pay_0", day=3)], bank=[credit(NET, day=3), end_of_statement(7, 11)])
    d.bank_lines.pop()  # statement now ends 7 November, two days after the payment
    r = run(d)
    assert (r.issues, r.totals.in_transit) == ([], 10000)


def test_amount_mismatch_both_ways():
    d = healthy(payments=[payment(amount=8000)], items=[item(amount=8000)], bank=[credit(8000 - 236)])
    assert found(d) == [("AMOUNT_MISMATCH", "PG1", "pay_1", 2000)]
    d = healthy(payments=[payment(amount=12000)], items=[item(amount=12000)], bank=[credit(12000 - 236)])
    assert found(d) == [("AMOUNT_MISMATCH", "PG1", "pay_1", 2000)]


def test_settlement_missing_and_short_in_bank():
    assert found(healthy(bank=[])) == [("SETTLEMENT_NOT_IN_BANK", "", "setl_1", NET)]
    assert found(healthy(bank=[credit(NET - 500)])) == [("SETTLEMENT_SHORT_IN_BANK", "", "setl_1", 500)]


def test_bank_reference_must_match_whole():
    assert found(healthy(bank=[credit(NET, "UTR_setl_12")]))[0][0] == "SETTLEMENT_NOT_IN_BANK"


def test_settlement_deducted_more_than_agreed():
    d = healthy(items=[item(fee=700)], bank=[credit(NET - 500)])
    assert found(d) == [("SETTLEMENT_DEDUCTION_MISMATCH", "PG1", "pay_1", 500)]


def test_refund_failed_and_later_retry():
    d = healthy(refunds=[refund(status="failed")])
    assert found(d) == [("REFUND_FAILED", "PG1", "pay_1", 10000)]
    d = healthy(refunds=[refund(status="failed"), refund("rfnd_2", day=12)],
                items=[item(), item("rfnd_2", -10000, "refund", 13, batch="b2")],
                bank=[credit(NET), credit(-10000, "UTR_b2", 13)])
    assert "REFUND_FAILED" not in [i[0] for i in found(d)]


def test_order_marked_refunded_but_no_refund():
    d = healthy(orders=[order(status="refunded")], refunds=[refund("r", "pay_0", "PG0", 1, "failed")])
    assert ("REFUND_NOT_FOUND", "PG1", "pay_1", 10000) in found(d)


def test_chargeback_deducted_only_when_it_cost_money():
    d = healthy(chargebacks=[dispute()], items=[item(), item("disp_1", -10000, "adjustment")],
                bank=[credit(NET - 10000)])
    assert found(d) == [("CHARGEBACK_DEDUCTED", "PG1", "pay_1", 10000)]
    assert found(healthy(chargebacks=[dispute("won")])) == []


COD = dict(payments=[], items=[])


def test_cod_paid_in_full_is_fine():
    d = healthy(orders=[order(method="cod", status="pending")], remits=[remit()], **COD,
                bank=[credit(10000, "REM1", 12, kind="IMPS")])
    assert found(d) == []


def test_cod_short_and_partial_remittances():
    cod = [order(method="cod", status="pending")]
    d = healthy(orders=cod, remits=[remit(9000)], **COD, bank=[credit(9000, "REM1", 12)])
    assert found(d) == [("COD_SHORT_REMITTED", "PG1", "AWB1", 1000)]
    d = healthy(orders=cod, remits=[remit(6000, 6000), remit(4000, 4000, ref="REM2")], **COD,
                bank=[credit(6000, "REM1"), credit(4000, "REM2")])
    assert found(d) == []


def test_cod_overdue_after_ten_days():
    other = order("PG0", method="cod", status="pending")
    base = dict(remits=[remit(order_id="PG0", day=9, month=12)], **COD, bank=[credit(10000, "REM1", 9, 12)])
    late = order(method="cod", status="pending", delivered=at(28))             # 11 days before 9 Dec
    assert found(healthy(orders=[other, late], **base)) == [("COD_NOT_REMITTED", "PG1", "", 10000)]
    on_time = order(method="cod", status="pending", delivered=at(29, 0, minute=5))  # exactly 10 days
    r = run(healthy(orders=[other, on_time], **base))
    assert (r.issues, r.totals.in_transit) == ([], 10000)


def test_returned_cod_parcel_owes_nothing():
    d = healthy(orders=[order(), order("PG2", method="cod", status="pending", delivery="rto")])
    assert found(d) == []


def test_cod_remittance_missing_from_bank():
    d = healthy(orders=[order(method="cod", status="pending")], remits=[remit()], **COD, bank=[])
    assert found(d) == [("REMITTANCE_NOT_IN_BANK", "", "REM1", 10000)]


def test_export_gap_is_a_notice_not_an_issue():
    """Razorpay exports a UTC month, so a 2 am IST order on the 1st has no payment row."""
    d = healthy(orders=[order(), order("PG2", day=1, hour=2)],
                items=[item(), item("pay_x", day=3, batch="b2")], bank=[credit(NET), credit(NET, "UTR_b2", 3)])
    r = run(d)
    assert r.issues == [] and r.totals.unlinked == 0
    assert any("export" in n for n in r.notices)


def test_missing_files_give_notices_not_false_alarms():
    r = run(healthy(items=[], bank=[]))
    assert r.issues == [] and r.totals.in_transit == 10000 and r.totals.received == 0
    assert any("settlement" in n.lower() for n in r.notices)
    r = run(data([], [payment(source="webhook")]))
    assert r.issues == [] and r.totals.received == 0


def test_empty_dataset():
    from app.recon.types import Dataset
    assert reconcile(Dataset(), "2026-11").issues == []


# ---- found in review ----

def test_split_batch_shortage_belongs_to_the_month_with_most_of_it():
    """One November refund inside a December batch must not move December's shortage."""
    d = data([order(), order("PG2", day=5, month=12, total=50000)],
             [payment(), payment("pay_2", "PG2", day=5, month=12, amount=50000)],
             refunds=[refund(amount=1000)],
             items=[item(), item("pay_2", 50000, day=7, month=12, batch="b2"),
                    item("rfnd_1", -1000, "refund", 7, 12, batch="b2")],
             bank=[credit(NET), credit(50000 - 236 - 1000 - 250, "UTR_b2", 7, 12)])
    assert found(d, "2026-12") == [("SETTLEMENT_SHORT_IN_BANK", "", "b2", 250)]
    assert found(d, "2026-11") == []


def test_short_credit_in_the_last_days_of_the_statement():
    d = healthy(items=[item(day=9, month=12)], bank=[credit(NET - 500, day=9, month=12)])
    assert found(d) == [("SETTLEMENT_SHORT_IN_BANK", "", "setl_1", 500)]


def test_refund_that_failed_twice_is_owed_once():
    two = [refund(status="failed"), refund("rfnd_2", status="failed", day=12)]
    assert found(healthy(refunds=two)) == [("REFUND_FAILED", "PG1", "pay_1", 10000)]
    on_dup = [refund("a", "pay_2", status="failed"), refund("b", "pay_2", status="failed", day=12)]
    assert found(healthy(**TWICE, refunds=on_dup, bank=[credit(2 * NET)])) == [("REFUND_FAILED", "PG1", "pay_2", 10000)]


def test_failed_refund_then_smaller_one_leaves_the_rest_owed():
    d = healthy(refunds=[refund(status="failed"), refund("rfnd_2", amount=4000, day=12)],
                items=[item(), item("rfnd_2", -4000, "refund", 13, batch="b2"), item("pay_0", batch="b2")],
                payments=[payment(), payment("pay_0", "PG0")], orders=[order(), order("PG0")],
                bank=[credit(NET), credit(NET - 4000, "UTR_b2", 13)])
    assert found(d) == [("REFUND_FAILED", "PG1", "pay_1", 6000)]


def test_deduction_nobody_recorded():
    d = healthy(items=[item(), item("disp_9", -5000, "adjustment")], bank=[credit(NET - 5000)])
    assert found(d) == [("UNKNOWN_DEDUCTION", "", "disp_9", 5000)]


def test_gateway_and_courier_credits_that_match_nothing():
    stray = [BankLine(date(2026, 11, 7), "NEFT/UTR999/RAZORPAY SOFTWARE PVT LTD", 700, 0),
             BankLine(date(2026, 11, 7), "NEFT/UTR998/SOME CUSTOMER", 800, 0)]
    assert found(healthy(bank=[credit(NET), *stray])) == [("UNMATCHED_BANK_CREDIT", "", "UTR999", 700)]


def test_captured_payment_on_an_order_still_pending():
    assert found(healthy(orders=[order(status="pending")])) == [("PAID_ORDER_STILL_PENDING", "PG1", "pay_1", 10000)]


def test_refunded_order_with_only_part_refunded():
    d = healthy(orders=[order(status="refunded")],
                refunds=[refund(amount=1000), refund("z", "pay_z", "PGZ", 1, "failed", 30)],
                items=[item(), item("rfnd_1", -1000, "refund")], bank=[credit(NET - 1000)])
    assert ("REFUND_NOT_FOUND", "PG1", "pay_1", 9000) in found(d)


def test_paid_order_with_blank_gateway():
    d = healthy(orders=[order(), order("PG2", gateway="")])
    assert found(d) == [("PAID_ORDER_NO_PAYMENT", "PG2", "", 10000)]


def test_cod_for_an_unknown_order_is_mentioned():
    r = run(healthy(remits=[remit(order_id="PG77")], bank=[credit(NET), credit(10000, "REM1", 12)]))
    assert any("COD" in n and "not in the store" in n for n in r.notices)


def test_parcel_remitted_short_is_flagged_before_day_eleven():
    o = order(method="cod", status="pending", delivered=at(1, month=12))
    d = healthy(orders=[o], remits=[remit(4000, 10000, day=5, month=12)], **COD, bank=[credit(4000, "REM1", 5, 12)])
    assert found(d) == [("COD_SHORT_REMITTED", "PG1", "AWB1", 6000)]


def test_second_part_of_a_split_remittance_is_still_in_transit():
    o = order(method="cod", status="pending", delivered=at(1, month=12))
    r = run(healthy(orders=[o], remits=[remit(4000, 4000, day=5, month=12)], **COD, bank=[credit(4000, "REM1", 5, 12)]))
    assert (r.issues, r.totals.in_transit) == ([], 6000)


def test_small_refund_does_not_decide_which_charge_is_the_extra():
    d = healthy(**TWICE, refunds=[refund(amount=1000)],
                bank=[credit(2 * NET)])
    assert found(d) == [("DUPLICATE_PAYMENT", "PG1", "pay_2", 10000)]


def test_wrong_amount_then_right_amount():
    d = healthy(payments=[payment(amount=5000), payment("pay_2", hour=13)],
                items=[item(amount=5000), item("pay_2")], bank=[credit(15000 - 472)])
    assert found(d) == [("DUPLICATE_PAYMENT", "PG1", "pay_1", 5000)]
