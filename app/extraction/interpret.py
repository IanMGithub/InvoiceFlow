"""Convert a provider's raw text into typed values, keeping the evidence."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from app.domain.normalize import clean_text, parse_cents, parse_currency, parse_date, parse_decimal
from app.extraction.base import RawField, RawInvoice

MONEY_COLUMNS = {
    "subtotal": "subtotal_cents",
    "tax": "tax_cents",
    "other_charges": "other_charges_cents",
    "total": "total_cents",
}


@dataclass
class Interpreted:
    values: dict = field(default_factory=dict)
    meta: dict = field(default_factory=dict)
    lines: list[tuple[dict, dict]] = field(default_factory=list)


def interpret(raw: RawInvoice, date_order: str) -> Interpreted:
    result = Interpreted()
    for name, item in raw.fields.items():
        value, problem = _convert(name, item, date_order)
        column = MONEY_COLUMNS.get(name, name)
        result.values[column] = value
        result.meta[column] = _meta(item, problem)
    for raw_line in raw.lines:
        values, meta = {}, {}
        for name, item in raw_line.items():
            column = "total_cents" if name == "total" else name
            values[column], problem = _convert(name, item, date_order)
            meta[column] = _meta(item, problem)
        result.lines.append((values, meta))
    return result


def _meta(item: RawField, problem: str | None) -> dict:
    return {
        "raw": item.text,
        "confidence": item.confidence,
        "page": item.page,
        "bbox": [round(v, 1) for v in item.bbox] if item.bbox else None,
        "note": item.note,
        "problem": problem,
    }


def _convert(name, item: RawField, date_order) -> tuple[str | int | date | Decimal | None, str | None]:
    """Return the value and "unreadable" or "ambiguous" if there is a problem."""
    if name in ("invoice_date", "due_date"):
        value, ambiguous = parse_date(item.text, date_order)
        if ambiguous:
            return value, "ambiguous"
    elif name in MONEY_COLUMNS:
        value = parse_cents(item.text)
    elif name in ("quantity", "unit_price"):
        value = parse_decimal(item.text)
    elif name == "currency":
        value = parse_currency(item.text)
    else:
        value = clean_text(item.text)
    return value, None if value is not None or not clean_text(item.text) else "unreadable"
