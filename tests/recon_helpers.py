"""Small hand-made datasets for rule tests. Defaults describe one healthy order."""
from datetime import date, datetime, timedelta, timezone

from app.recon.types import (BankLine, Chargeback, CodRemittance, Dataset, Order, Payment, Refund,
                             SettlementItem)

IST = timezone(timedelta(hours=5, minutes=30))


def at(d, h=12, month=11, minute=0):
    return datetime(2026, month, d, h, minute, tzinfo=IST)


def order(id="PG1", day=5, total=10000, method="prepaid", gateway="razorpay", status="paid",
          delivered=None, delivery="delivered", hour=12, month=11):
    return Order(id, at(day, hour, month), total, method, gateway if method == "prepaid" else "",
                 status, delivery, delivered or at(day + 2, month=month))


def payment(id="pay_1", order_id="PG1", day=5, amount=10000, status="captured", gateway="razorpay",
            hour=12, month=11, source="file"):
    return Payment(gateway, id, order_id, amount, status, 200, 36, at(day, hour, month), source)


def item(entity="pay_1", amount=10000, type="payment", day=7, month=11, batch="setl_1", fee=200, tax=36,
         gateway="razorpay"):
    if type != "payment":
        fee = tax = 0
    return SettlementItem(gateway, batch, type, entity, amount, fee, tax, date(2026, month, day), "UTR_" + batch)


def credit(amount, ref="UTR_setl_1", day=7, month=11, kind="NEFT"):
    return BankLine(date(2026, month, day), f"{kind}/{ref}/X", amount, 0)


def end_of_statement(day=9, month=12):
    """An unrelated line, so the statement covers this date."""
    return BankLine(date(2026, month, day), "ACH/GST PAYMENT", 0, 100)


def refund(id="rfnd_1", payment_id="pay_1", order_id="PG1", amount=10000, status="processed", day=10):
    return Refund(id, "razorpay", order_id, payment_id, amount, status, at(day))


def dispute(status="lost", amount=10000, day=12):
    return Chargeback("disp_1", "razorpay", "pay_1", amount, status, date(2026, 11, day))


def remit(amount=10000, collected=10000, order_id="PG1", awb="AWB1", ref="REM1", day=12, month=11):
    return CodRemittance("Delhivery", awb, order_id, collected, amount, ref, date(2026, month, day))


def data(orders=(), payments=(), refunds=(), chargebacks=(), items=(), remits=(), bank=()):
    return Dataset(list(orders), list(payments), list(refunds), list(chargebacks), list(items),
                   list(remits), [end_of_statement(1, 11), *bank, end_of_statement()])
