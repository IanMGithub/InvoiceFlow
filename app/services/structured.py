"""Turn structured JSON into the same raw form that extraction produces."""

from app.domain.normalize import format_cents
from app.extraction.base import HEADER_FIELDS, LINE_FIELDS, RawField, RawInvoice


def raw_from_payload(payload: dict) -> RawInvoice:
    def fields(source: dict, names) -> dict[str, RawField]:
        return {
            name: RawField(str(source[name]), "provided")
            for name in names if source.get(name) is not None
        }

    return RawInvoice(
        fields=fields(payload, HEADER_FIELDS),
        lines=[fields(line, LINE_FIELDS) for line in payload.get("lines") or []],
    )


def payload_from_prototype(data: dict) -> dict:
    """Read the prototype's JSON format, which gave amounts in cents."""

    def money(value):
        return format_cents(value) if isinstance(value, int) else value

    return {
        "invoice_number": data.get("invoice_number"),
        "invoice_date": data.get("invoice_date"),
        "vendor_name": data.get("vendor_name"),
        "po_number": data.get("po_reference"),
        "currency": data.get("currency"),
        "total": money(data.get("stated_total_cents")),
        "lines": [
            {
                "item_code": line.get("item_code"),
                "description": line.get("description"),
                "quantity": line.get("quantity"),
                "unit_price": money(line.get("unit_price_cents")),
                "total": money(line.get("stated_line_total_cents")),
            }
            for line in data.get("line_items") or []
        ],
    }
