"""Turns each source file into rows that match our tables.

This is the only place that knows about file formats: units (paise or rupees),
time zones and column names all stop here.
"""
import csv
import io
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

IST = timezone(timedelta(hours=5, minutes=30))


MAX_PAISE = 10 ** 15  # ten lakh crore rupees; anything larger is a broken file


class ParseError(Exception):
    def __init__(self, line: int, column: str, message: str):
        self.line, self.column, self.message = line, column, message
        super().__init__(f"Line {line}, column '{column}': {message}" if column else message)


@dataclass
class ParsedFile:
    kind: str
    rows: list[dict]


# ---- value converters: each takes text and raises ValueError when it is wrong ----

def in_range(amount: int) -> int:
    if abs(amount) > MAX_PAISE:
        raise ValueError("is too large to be an amount")
    return amount


def to_paise(s: str) -> int:
    """Rupees as text -> integer paise, without floats."""
    if not s.strip():
        return 0
    try:
        paise = Decimal(s.strip()) * 100
        if paise != paise.to_integral_value():
            raise ValueError("has more than two decimal places")
        return in_range(int(paise))
    except (InvalidOperation, OverflowError):
        raise ValueError(f"'{s}' is not an amount") from None


def paise(s: str) -> int:
    if not s:
        return 0
    try:
        amount = int(s)
    except ValueError:
        raise ValueError(f"'{s[:30]}' is not a whole number of paise") from None
    return in_range(amount)


def text(s: str) -> str:
    return s


def needed(s: str) -> str:
    if not s:
        raise ValueError("is empty")
    return s


def lower(s: str) -> str:
    return s.lower()


def order_ref(s: str) -> str:
    return s.upper()


def rupees_only(s: str) -> str:
    if s != "INR":
        raise ValueError(f"'{s}' is not supported, only INR")
    return s


def one_of(**names):
    def convert(s: str) -> str:
        if s.lower() not in names:
            raise ValueError(f"'{s}' is not one of {', '.join(names)}")
        return names[s.lower()]
    return convert


def unix_time(s: str) -> datetime:
    return datetime.fromtimestamp(int(s), timezone.utc)


def iso_time(s: str) -> datetime:
    t = datetime.fromisoformat(s)
    return (t if t.tzinfo else t.replace(tzinfo=IST)).astimezone(timezone.utc)


def optional_time(s: str):
    return iso_time(s) if s else None


def ist_time(s: str) -> datetime:
    return datetime.strptime(s, "%d-%m-%Y %H:%M:%S").replace(tzinfo=IST).astimezone(timezone.utc)


def day(fmt: str):
    return lambda s: datetime.strptime(s, fmt).date()


# ---- one entry per file: source column -> (our field, converter). None = checked, not stored. ----

ITEM_TYPE = one_of(payment="payment", refund="refund", adjustment="adjustment")

FORMATS = {
    "store_orders": ({
        "order_id": ("order_id", lambda s: order_ref(needed(s))),
        "created_at": ("created_at", iso_time),
        "customer_email": ("customer_email", text),
        "total": ("total", lambda s: to_paise(needed(s))),
        "payment_method": ("payment_method", one_of(prepaid="prepaid", cod="cod", none="none")),
        "gateway": ("gateway", lower),
        "financial_status": ("financial_status", lower),
        "delivery_status": ("delivery_status", lower),
        "delivered_at": ("delivered_at", optional_time),
        "tags": ("tags", text),
    }, {}),
    "razorpay_payments": ({
        "id": ("payment_id", needed),
        "order_receipt": ("order_id", order_ref),
        "amount": ("amount", lambda s: paise(needed(s))),
        "currency": (None, rupees_only),
        "status": ("status", one_of(captured="captured", failed="failed")),
        "method": ("method", lower),
        "fee": ("fee", paise),
        "tax": ("tax", paise),
        "created_at": ("created_at", unix_time),
    }, {"gateway": "razorpay", "source": "file"}),
    "cashfree_payments": ({
        "cf_payment_id": ("payment_id", needed),
        "order_id": ("order_id", order_ref),
        "payment_amount": ("amount", lambda s: to_paise(needed(s))),
        "payment_currency": (None, rupees_only),
        "payment_status": ("status", one_of(success="captured", failed="failed")),
        "payment_group": ("method", lower),
        "payment_time": ("created_at", ist_time),
        "service_charge": ("fee", to_paise),
        "service_tax": ("tax", to_paise),
    }, {"gateway": "cashfree", "source": "file"}),
    "refunds": ({
        "refund_id": ("refund_id", needed),
        "gateway": ("gateway", lower),
        "order_id": ("order_id", order_ref),
        "payment_id": ("payment_id", text),
        "amount": ("amount", lambda s: to_paise(needed(s))),
        "status": ("status", one_of(processed="processed", failed="failed")),
        "created_at": ("created_at", iso_time),
    }, {"source": "file"}),
    "chargebacks": ({
        "dispute_id": ("dispute_id", needed),
        "gateway": ("gateway", lower),
        "payment_id": ("payment_id", needed),
        "amount": ("amount", lambda s: to_paise(needed(s))),
        "reason": ("reason", text),
        "status": ("status", one_of(open="open", won="won", lost="lost")),
        "opened_at": ("opened_at", day("%Y-%m-%d")),
    }, {}),
    "razorpay_settlements": ({
        "settlement_id": ("settlement_id", needed),
        "type": ("item_type", ITEM_TYPE),
        "entity_id": ("entity_id", needed),
        "amount": ("amount", lambda s: paise(needed(s))),
        "fee": ("fee", paise),
        "tax": ("tax", paise),
        "settled_on": ("settled_on", day("%Y-%m-%d")),
        "utr": ("utr", text),
    }, {"gateway": "razorpay"}),
    "cashfree_settlements": ({
        "settlement_id": ("settlement_id", needed),
        "transfer_type": ("item_type", ITEM_TYPE),
        "reference_id": ("entity_id", needed),
        "amount": ("amount", lambda s: to_paise(needed(s))),
        "service_charge": ("fee", to_paise),
        "service_tax": ("tax", to_paise),
        "settlement_date": ("settled_on", day("%d/%m/%Y")),
        "utr_no": ("utr", text),
    }, {"gateway": "cashfree"}),
    "cod_remittances": ({
        "courier": ("courier", text),
        "awb": ("awb", needed),
        "order_id": ("order_id", order_ref),
        "cod_collected": ("collected", lambda s: to_paise(needed(s))),
        "remitted_amount": ("remitted", lambda s: to_paise(needed(s))),
        "remittance_ref": ("remittance_ref", text),
        "remittance_date": ("remittance_date", day("%Y-%m-%d")),
    }, {}),
    "bank_statement": ({
        "date": ("date", day("%d-%b-%Y")),
        "narration": ("narration", text),
        "credit": ("credit", to_paise),
        "debit": ("debit", to_paise),
        "balance": ("balance", to_paise),
    }, {}),
}


def detect_kind(header: list[str]) -> str:
    """Recognise a file by its columns, so file names do not matter."""
    best, best_found = None, 0.0
    for kind, (columns, _) in FORMATS.items():
        found = len(columns.keys() & set(header)) / len(columns)
        if found == 1:
            return kind
        if found > best_found:
            best, best_found = kind, found
    if best_found >= 0.6:
        missing = [c for c in FORMATS[best][0] if c not in header]
        raise ParseError(1, missing[0], f"missing from what looks like a {best} file "
                                        f"(missing: {', '.join(missing)})")
    raise ParseError(1, "", "This does not look like any of the nine known files. Check its header row.")


def parse_file(content: str) -> ParsedFile:
    if "\x00" in content:
        raise ParseError(1, "", "This is not a CSV text file. Export it as CSV (UTF-8).")
    # Accept Windows, Unix and old Mac line endings.
    content = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    reader = csv.reader(io.StringIO(content))
    try:
        return _parse(reader)
    except csv.Error as e:
        raise ParseError(reader.line_num, "", f"Line {reader.line_num} cannot be read: {e}.") from None


def _parse(reader) -> ParsedFile:
    header = [h.strip() for h in next(reader, [])]
    kind = detect_kind(header)
    columns, constants = FORMATS[kind]
    position = {name: header.index(name) for name in columns}
    rows = []
    for cells in reader:
        if not any(c.strip() for c in cells):
            continue
        if len(cells) != len(header):
            raise ParseError(reader.line_num, header[min(len(cells), len(header) - 1)],
                             f"expected {len(header)} columns, found {len(cells)}")
        row = dict(constants)
        for name, (field, convert) in columns.items():
            try:
                value = convert(cells[position[name]].strip())
            except (ValueError, OverflowError, OSError) as e:
                raise ParseError(reader.line_num, name, str(e)) from None
            if field:
                row[field] = value
        rows.append(row)
    return ParsedFile(kind, rows)
