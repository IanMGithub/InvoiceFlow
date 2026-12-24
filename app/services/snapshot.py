"""Plain, JSON-ready copies of invoices, for the API and for decisions."""

from datetime import date, datetime
from decimal import Decimal

from app.domain.normalize import format_number
from app.models import Invoice, InvoiceLine

HEADER = (
    "vendor_id", "vendor_name", "vendor_address", "vendor_contact",
    "invoice_number", "invoice_date", "due_date", "po_number", "purchase_order_id",
    "subtotal_cents", "tax_cents", "other_charges_cents", "total_cents",
    "currency", "payment_terms",
)
LINE = (
    "id", "position", "item_code", "description", "quantity", "unit_price",
    "total_cents", "purchase_order_line_id", "match_method",
)


def plain(value):
    if isinstance(value, Decimal):
        return format_number(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return value


def line_snapshot(line: InvoiceLine) -> dict:
    return {name: plain(getattr(line, name)) for name in LINE}


def invoice_snapshot(invoice: Invoice) -> dict:
    return {
        **{name: plain(getattr(invoice, name)) for name in HEADER},
        "document_sha256": invoice.document.sha256,
        "lines": [line_snapshot(line) for line in invoice.lines],
        "accepted_exceptions": [
            {"code": e.code, "message": e.message, "reason": e.resolution_note, "by": e.resolved_by}
            for e in invoice.exceptions if e.status == "accepted"
        ],
    }
