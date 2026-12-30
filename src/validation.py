"""Pure row validation. No database reads, writes or duplicate suppression."""
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, ROUND_HALF_UP, localcontext

from src.config import USD_PER_UNIT

IDS = {"orders": "order_id", "tracking": "event_id", "invoices": "invoice_id"}
EVENTS = ("PickedUp", "InTransit", "Delayed", "OutForDelivery", "Delivered")
ORDER_STATES = EVENTS + ("Pending", "Confirmed", "Shipped", "Cancelled")
DAY = r"[0-9]{4}(?:-[0-9]{2}-[0-9]{2}|/[0-9]{2}/[0-9]{2})"
STAMP = DAY + r"T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])?"


@dataclass(frozen=True)
class Result:
    source: str
    record_id: str | None
    raw_payload: str
    row: dict | None = None
    reason: str | None = None
    usd_per_unit: Decimal | None = None


class Invalid(ValueError):
    """A source field cannot be safely normalized."""


def required(row, field):
    value = row.get(field)
    if value is None or (isinstance(value, str) and not value.strip()):
        raise Invalid(f"{field}: required")
    if not isinstance(value, str) or "\x00" in value:
        raise Invalid(f"{field}: expected text without NUL")
    return value.strip()


def storable(text):
    """SQLite text must be UTF-8. Damaged characters decode to lone surrogates."""
    try:
        text.encode("utf-8")
        return True
    except UnicodeEncodeError:
        return False


def choice(row, field, allowed):
    value = required(row, field)
    for label in allowed:
        if label.casefold() == value.casefold():
            return label
    raise Invalid(f"{field}: unsupported value {value!r}")


def temporal(row, field):
    value = required(row, field)
    day_only = field == "invoice_date"
    if not re.fullmatch(DAY if day_only else STAMP, value):
        raise Invalid(f"{field}: unsupported {'date' if day_only else 'timestamp'} {value!r}")
    try:
        iso = value.replace("/", "-")
        if day_only:
            return date.fromisoformat(iso).isoformat()
        instant = datetime.fromisoformat(iso)
        if instant.tzinfo is None:
            instant = instant.replace(tzinfo=UTC)
        return instant.astimezone(UTC).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        raise Invalid(f"{field}: invalid calendar date or time {value!r}") from None


def cents(row, field, currency):
    value = required(row, field)
    if value.startswith(("$", "€")):
        if value[0] != {"USD": "$", "EUR": "€"}[currency]:
            raise Invalid(f"{field}: symbol disagrees with {currency}")
        value = value[1:].strip()
    if not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?", value):
        raise Invalid(f"{field}: invalid decimal amount {value!r}")
    amount = Decimal(value)
    if amount < 0:
        raise Invalid(f"{field}: negative amount")
    with localcontext() as ctx:
        ctx.prec = len(value) + 10
        result = (amount * USD_PER_UNIT[currency] * 100).to_integral_value(rounding=ROUND_HALF_UP)
    if result > 2**63 - 1:
        raise Invalid(f"{field}: exceeds SQLite integer range")
    return int(result)


def validate(source, record):
    """Accept a decoded CSV/JSON record. Unknown feed names are programmer errors."""
    key = IDS[source]
    raw = json.dumps(record, sort_keys=False, separators=(",", ":"))
    record_id = None
    try:
        if not isinstance(record, dict):
            raise Invalid("record: expected an object")
        record_id = required(record, key)
        if not storable(record_id):
            record_id = None
        if not storable(json.dumps(record, ensure_ascii=False)):
            raise Invalid("record: text is not valid UTF-8")
        if None in record:
            raise Invalid("record: unexpected extra CSV fields")
        try:
            json.dumps(record, allow_nan=False)
        except ValueError:
            raise Invalid("record: non-finite JSON number") from None
        row = {key: record_id, "raw_payload": raw}
        for field in ("order_id", "carrier"):
            row[field] = required(record, field)
        rate = None
        if source == "tracking":
            row["status"] = choice(record, "status", EVENTS)
            for field in ("event_timestamp", "received_at"):
                row[field] = temporal(record, field)
        else:
            row["shipment_id"] = required(record, "shipment_id")
            currency = choice(record, "currency", USD_PER_UNIT)
            rate = USD_PER_UNIT[currency]
            if source == "orders":
                row["customer_id"] = required(record, "customer_id")
                row["customer_tier"] = choice(record, "customer_tier", ("Standard", "Enterprise"))
                row["order_status"] = choice(record, "order_status", ORDER_STATES)
                for field in ("order_date", "promised_at"):
                    row[field] = temporal(record, field)
                if row["promised_at"] < row["order_date"]:
                    raise Invalid("promised_at: precedes order_date")
                amounts = ("order_value", "contracted_rate")
            else:
                row["invoice_date"] = temporal(record, "invoice_date")
                amounts = ("invoiced_amount", "refund_claim")
            for field in amounts:
                row[field + "_usd_cents"] = cents(record, field, currency)
        return Result(source, record_id, raw, row=row, usd_per_unit=rate)
    except Invalid as error:
        return Result(source, record_id, raw, reason=str(error))
