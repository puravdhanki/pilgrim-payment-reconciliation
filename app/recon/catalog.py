"""What each issue type means to finance and what to do about it."""
from typing import NamedTuple


class Kind(NamedTuple):
    label: str
    action: str
    customer_owed: bool = False
    done: str = ""  # offered as the start of the note when finance resolves it


CATALOG = {
    "SETTLEMENT_NOT_IN_BANK": Kind("Settlement never reached the bank",
                                   "Send the gateway the UTR and ask for proof of transfer.",
                                   done="Gateway confirmed the transfer"),
    "SETTLEMENT_SHORT_IN_BANK": Kind("Settlement arrived short", "Ask the gateway to explain the deduction.",
                                     done="Gateway explained the deduction"),
    "SETTLEMENT_EXCESS_IN_BANK": Kind("Settlement arrived with extra money", "Ask the gateway what the extra is for.",
                                      done="Gateway explained the extra money"),
    "REMITTANCE_NOT_IN_BANK": Kind("COD transfer never reached the bank",
                                   "Send the courier the reference and ask for proof of transfer.",
                                   done="Courier confirmed the transfer"),
    "REMITTANCE_SHORT_IN_BANK": Kind("COD transfer arrived short", "Ask the courier to pay the balance.",
                                     done="Courier paid the balance"),
    "REMITTANCE_EXCESS_IN_BANK": Kind("COD transfer arrived with extra money", "Ask the courier what the extra is for.",
                                      done="Courier explained the extra money"),
    "COD_NOT_REMITTED": Kind("COD cash overdue from courier", "Claim the cash from the courier.",
                             done="Courier sent the cash"),
    "COD_SHORT_REMITTED": Kind("Courier sent less COD cash", "Claim the balance, quoting the AWB.",
                               done="Courier paid the balance"),
    "COD_EXCESS_REMITTED": Kind("Courier sent too much COD cash", "Check whether another parcel was credited here.",
                                done="Returned the extra cash"),
    "PAYMENT_NOT_SETTLED": Kind("Payment never settled", "Ask the gateway which settlement it belongs to.",
                                done="Gateway settled the payment"),
    "DUPLICATE_PAYMENT": Kind("Customer charged twice", "Refund the second payment.", True,
                              done="Refunded the second payment"),
    "PAYMENT_WITHOUT_ORDER": Kind("Payment with no order", "Find the customer, then create the order or refund.", True,
                                  done="Refunded the customer"),
    "PAID_ORDER_PAYMENT_FAILED": Kind("Shipped but payment failed", "Ask the customer to pay and correct the order.",
                                      done="Customer paid again"),
    "PAID_ORDER_NO_PAYMENT": Kind("Marked paid, no payment found", "Check how the order was marked paid.",
                                  done="Found the payment"),
    "CHARGEBACK_DEDUCTED": Kind("Chargeback deducted", "Contest it if open. Otherwise book the loss.",
                                done="Contested the chargeback"),
    "REFUND_FAILED": Kind("Refund failed", "Retry the refund or pay the customer another way.", True,
                          done="Sent the refund again"),
    "REFUND_NOT_FOUND": Kind("Refund never sent", "Send the refund or correct the order status.", True,
                             done="Sent the refund"),
    "REFUND_EXCEEDS_PAYMENT": Kind("Refunded more than was paid", "Recover the extra amount.",
                                   done="Recovered the extra amount"),
    "AMOUNT_MISMATCH": Kind("Paid amount differs from order", "Check for an edited order or a discount error.",
                            done="Corrected the order amount"),
    "SETTLEMENT_DEDUCTION_MISMATCH": Kind("Wrong amount settled", "Ask the gateway to correct the deduction.",
                                          done="Gateway corrected the deduction"),
    "UNKNOWN_DEDUCTION": Kind("Unexplained deduction", "Ask the gateway what it was for.",
                              done="Gateway explained the deduction"),
    "UNMATCHED_BANK_CREDIT": Kind("Bank credit nobody can place", "Ask the sender which settlement it belongs to.",
                                  done="Sender explained the credit"),
    "PAID_ORDER_STILL_PENDING": Kind("Paid but order still pending", "Mark the order paid and ship it.",
                                     done="Marked the order paid"),
}


def is_urgent(issue_type: str, amount: int, large: int) -> bool:
    """Urgent: a customer is waiting for their money, or the sum is large."""
    return CATALOG[issue_type].customer_owed or amount >= large
