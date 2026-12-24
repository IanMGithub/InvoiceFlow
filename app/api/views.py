"""Response bodies."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.approval import blocking
from app.domain.normalize import format_number
from app.models import (
    AuditEvent, CheckRun, Decision, ExtractionRun, Invoice, InvoiceException,
    PurchaseOrder, Vendor,
)
from app.services import loading
from app.services.snapshot import HEADER, line_snapshot, plain


def exception_view(e: InvoiceException) -> dict:
    names = (
        "id", "code", "category", "severity", "waivable", "field", "line_position",
        "message", "expected", "actual", "recommendation", "related_invoice_id",
        "status", "resolution_note", "resolved_by", "resolved_at", "created_at",
    )
    return {name: plain(getattr(e, name)) for name in names}


def invoice_row(invoice: Invoice) -> dict:
    open_ones = [e for e in invoice.exceptions if e.status == "open"]
    critical = len(blocking(open_ones))
    return {
        "id": invoice.id,
        **{name: plain(getattr(invoice, name)) for name in (
            "vendor_name", "invoice_number", "invoice_date", "due_date",
            "total_cents", "currency", "status", "failure_message", "created_at",
        )},
        "vendor": invoice.vendor.name if invoice.vendor else None,
        "file_name": invoice.document.original_name,
        "open_critical": critical,
        "open_warnings": len(open_ones) - critical,
        "ready_to_approve": invoice.status == "needs_review" and critical == 0,
    }


def invoice_detail(session: Session, invoice: Invoice) -> dict:
    session.refresh(invoice)
    runs = session.scalars(
        select(ExtractionRun).where(ExtractionRun.invoice_id == invoice.id)
        .order_by(ExtractionRun.id)
    )
    decisions = session.scalars(
        select(Decision).where(Decision.invoice_id == invoice.id).order_by(Decision.id)
    )
    last_check = session.scalar(
        select(CheckRun.created_at).where(CheckRun.invoice_id == invoice.id)
        .order_by(CheckRun.id.desc()).limit(1)
    )
    po = invoice.purchase_order
    return {
        **invoice_row(invoice),
        **{name: plain(getattr(invoice, name)) for name in HEADER},
        "version": invoice.version,
        "failure_code": invoice.failure_code,
        "vendor_match": invoice.vendor_match,
        "field_meta": {k: v for k, v in (invoice.field_meta or {}).items() if not k.startswith("_")},
        "lines": [{**line_snapshot(line), "field_meta": line.field_meta} for line in invoice.lines],
        "document": {
            "name": invoice.document.original_name,
            "media_type": invoice.document.media_type,
            "size_bytes": invoice.document.size_bytes,
            "source_type": invoice.document.source_type,
        },
        "exceptions": [exception_view(e) for e in invoice.exceptions],
        "purchase_order": purchase_order_detail(session, po, invoice.id) if po else None,
        "extraction_runs": [
            {name: plain(getattr(run, name)) for name in
             ("provider", "status", "error_code", "error_message", "created_at")}
            for run in runs
        ],
        "decisions": [
            {name: plain(getattr(d, name)) for name in
             ("action", "actor", "reason", "invoice_version", "created_at")}
            for d in decisions
        ],
        "last_checked_at": plain(last_check),
    }


def purchase_order_row(session: Session, po: PurchaseOrder) -> dict:
    return _purchase_order(po, loading.purchase_order_data(session, po))


def purchase_order_detail(session, po: PurchaseOrder, excluding_invoice_id=None) -> dict:
    data = loading.purchase_order_data(session, po, excluding_invoice_id)
    invoices = session.scalars(
        select(Invoice).where(Invoice.purchase_order_id == po.id).order_by(Invoice.id)
    )
    return {
        **_purchase_order(po, data),
        "lines": [
            {
                "id": line.id, "item_code": line.item_code, "description": line.description,
                "quantity": format_number(line.quantity),
                "unit_price": format_number(line.unit_price),
                "billed_quantity": format_number(line.billed_quantity),
                "remaining_quantity": format_number(line.quantity - line.billed_quantity),
            }
            for line in data.lines
        ],
        "invoices": [invoice_row(invoice) for invoice in invoices],
    }


def _purchase_order(po: PurchaseOrder, data) -> dict:
    if data.billed_cents <= 0 and not any(line.billed_quantity for line in data.lines):
        billing = "not_billed"
    elif all(line.billed_quantity >= line.quantity for line in data.lines):
        billing = "fully_billed"
    else:
        billing = "partly_billed"
    return {
        "id": po.id, "po_number": po.po_number, "vendor_id": po.vendor_id,
        "vendor": po.vendor.name, "currency": po.currency,
        "order_date": plain(po.order_date), "status": po.status,
        "total_cents": po.total_cents, "billed_cents": data.billed_cents,
        "remaining_cents": po.total_cents - data.billed_cents,
        "billing_status": billing, "pending_invoice_ids": data.pending_invoice_ids,
    }


def vendor_view(vendor: Vendor) -> dict:
    names = ("id", "vendor_code", "name", "aliases", "email", "address")
    return {name: getattr(vendor, name) for name in names}


def event_view(event: AuditEvent, invoice_number: str | None = None) -> dict:
    names = ("id", "event_type", "entity_type", "entity_id", "invoice_id",
             "actor", "details", "created_at")
    return {**{name: plain(getattr(event, name)) for name in names},
            "invoice_number": invoice_number}
