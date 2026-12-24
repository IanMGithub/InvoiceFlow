"""Request bodies. Text amounts and dates become typed values here."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from app.domain.normalize import clean_text, parse_cents, parse_currency, parse_date, parse_decimal


def _optional(parse, message):
    def convert(value):
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        result = parse(value) if isinstance(value, (str, int)) else None
        if result is None:
            raise ValueError(message)
        return result

    return BeforeValidator(convert)


def _iso_date(value):
    # Slashed dates are refused: a correction must not be ambiguous itself.
    text = str(value).strip()
    return parse_date(text)[0] if len(text) == 10 and text[4] == "-" else None


Text = Annotated[
    Annotated[str, Field(max_length=5000)] | None,
    BeforeValidator(lambda value: clean_text(value) if isinstance(value, str) else value),
]
Cents = Annotated[int | None, _optional(parse_cents, "Enter an amount such as 1,250.00.")]
Number = Annotated[Decimal | None, _optional(parse_decimal, "Enter a number such as 12.5.")]
Day = Annotated[date | None, _optional(_iso_date, "Enter a date as YYYY-MM-DD.")]
Currency = Annotated[str | None, _optional(parse_currency, "Enter a three-letter currency code.")]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Positive = Annotated[Decimal, BeforeValidator(parse_decimal), Field(gt=0)]
NotNegative = Annotated[Decimal, BeforeValidator(parse_decimal), Field(ge=0)]


def _storable(value):
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ValueError("The text contains invalid characters.") from exc
    return value


# SQLite integers have 64 bits.
Id = Annotated[int, Field(ge=1, le=2**63 - 1)]
Offset = Annotated[int, Field(ge=0, le=2**63 - 1)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Versioned(Body):
    version: Id


class FieldChanges(Body):
    """Only the fields present in the request are changed or confirmed."""

    vendor_name: Text = None
    vendor_address: Text = None
    vendor_contact: Text = None
    invoice_number: Text = None
    invoice_date: Day = None
    due_date: Day = None
    po_number: Text = None
    subtotal: Cents = None
    tax: Cents = None
    other_charges: Cents = None
    total: Cents = None
    currency: Currency = None
    payment_terms: Text = None


class LineIn(Body):
    id: Id | None = None
    item_code: Text = None
    description: Text = None
    quantity: Number = None
    unit_price: Number = None
    total: Cents = None
    po_line_id: Id | None = None
    confirm: bool = False


class CorrectionIn(Versioned):
    fields: FieldChanges = Field(default_factory=FieldChanges)
    lines: list[LineIn] | None = Field(default=None, max_length=500)
    vendor_id: Id | None = None
    remember_vendor_name: bool = False


class ReasonIn(Versioned):
    reason: Reason


class ApprovalIn(Versioned):
    note: Text = None


class NoteIn(Body):
    note: Reason


Scalar = Annotated[
    str | int | Annotated[float, Field(allow_inf_nan=False)] | None, BeforeValidator(_storable)
]


class StructuredLineIn(Body):
    item_code: Scalar = None
    description: Scalar = None
    quantity: Scalar = None
    unit_price: Scalar = None
    total: Scalar = None


class StructuredInvoiceIn(Body):
    """Values stay as sent, so a bad one becomes an exception to review."""

    vendor_name: Scalar = None
    vendor_address: Scalar = None
    vendor_contact: Scalar = None
    invoice_number: Scalar = None
    invoice_date: Scalar = None
    due_date: Scalar = None
    po_number: Scalar = None
    subtotal: Scalar = None
    tax: Scalar = None
    other_charges: Scalar = None
    total: Scalar = None
    currency: Scalar = None
    payment_terms: Scalar = None
    lines: list[StructuredLineIn] = Field(default_factory=list, max_length=500)


class VendorIn(Body):
    name: Name
    vendor_code: Text = None
    aliases: list[Name] = Field(default_factory=list, max_length=50)
    email: Text = None
    address: Text = None


class PoLineIn(Body):
    item_code: Name
    description: Name
    quantity: Positive
    unit_price: NotNegative


class PurchaseOrderIn(Body):
    po_number: Name
    vendor_id: Id
    currency: Annotated[str, StringConstraints(pattern="^[A-Z]{3}$")] = "USD"
    order_date: Day = None
    lines: list[PoLineIn] = Field(min_length=1, max_length=500)


class PoStatusIn(Body):
    status: Literal["open", "closed", "cancelled"]
