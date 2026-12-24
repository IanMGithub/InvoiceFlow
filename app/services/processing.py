"""Take a stored document through extraction and checks."""

import json
import logging
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.extraction.base import ExtractionError, ExtractionProvider, RawInvoice
from app.extraction.document import DocumentError, read_document
from app.extraction.interpret import interpret
from app.models import ExtractionRun, Invoice, InvoiceLine
from app.services import audit
from app.services.checks import run_checks
from app.services.structured import raw_from_payload
from app.storage import FileStorage

logger = logging.getLogger("invoiceflow")

HEADER_COLUMNS = (
    "vendor_name", "vendor_address", "vendor_contact", "invoice_number",
    "invoice_date", "due_date", "po_number", "subtotal_cents", "tax_cents",
    "other_charges_cents", "total_cents", "currency", "payment_terms",
)


def process_document(
    session: Session, invoice_id: int, settings: Settings, storage: FileStorage,
    providers: Sequence[ExtractionProvider], actor: str,
) -> Invoice:
    """Always ends in needs_review or processing_failed, never in between."""
    invoice = session.get_one(Invoice, invoice_id)
    invoice.status = "processing"
    invoice.failure_code = invoice.failure_message = None
    audit.record(session, "extraction.started", actor, entity_id=invoice.id)
    session.commit()

    try:
        data = storage.read(invoice.document.storage_key)
        if invoice.document.media_type == "application/json":
            raw, notes = raw_from_payload(json.loads(data)), {}
            session.add(ExtractionRun(
                invoice_id=invoice.id, provider="structured", status="completed",
                output=raw.to_dict(),
            ))
        else:
            document = read_document(data, settings.max_pdf_pages)
            raw, notes = _extract(session, invoice, document, providers)
        apply_extraction(session, invoice, raw, notes, settings, audit.SYSTEM)
        session.commit()
    except DocumentError as exc:
        session.rollback()
        _fail(session, invoice_id, exc.code, exc.message)
    except Exception as exc:
        session.rollback()
        # The type only: messages can contain invoice contents.
        logger.error("Processing invoice %s failed: %s", invoice_id, type(exc).__name__)
        _fail(
            session, invoice_id, "INTERNAL_ERROR",
            "Something went wrong while processing this invoice. You can try again.",
        )
    return session.get_one(Invoice, invoice_id)


def _extract(session, invoice, document, providers) -> tuple[RawInvoice, dict]:
    if document.is_empty():
        session.add(ExtractionRun(
            invoice_id=invoice.id, provider="none", status="failed",
            error_code="NO_TEXT", error_message="The PDF contains no readable text.",
        ))
        return RawInvoice(), {"no_text": True}

    notes = {}
    for provider in providers:
        try:
            raw = provider.extract(document)
        except ExtractionError as exc:
            session.add(ExtractionRun(
                invoice_id=invoice.id, provider=provider.name, status="failed",
                error_code=exc.code, error_message=exc.message,
            ))
            audit.record(
                session, "extraction.failed", audit.SYSTEM, entity_id=invoice.id,
                provider=provider.name, code=exc.code, message=exc.message,
            )
            notes["fallback"] = exc.message
            continue
        session.add(ExtractionRun(
            invoice_id=invoice.id, provider=provider.name, status="completed",
            output=raw.to_dict(),
        ))
        audit.record(
            session, "extraction.completed", audit.SYSTEM, entity_id=invoice.id,
            provider=provider.name, fields=len(raw.fields), lines=len(raw.lines),
        )
        return raw, notes
    return RawInvoice(), {**notes, "no_provider": True}


def apply_extraction(
    session: Session, invoice: Invoice, raw: RawInvoice, notes: dict,
    settings: Settings, actor: str,
) -> None:
    result = interpret(raw, settings.date_order)
    for column in HEADER_COLUMNS:
        setattr(invoice, column, result.values.get(column))
    invoice.field_meta = {**result.meta, "_extraction": notes}
    invoice.vendor_match = None
    invoice.lines.clear()
    session.flush()
    for position, (values, meta) in enumerate(result.lines, start=1):
        invoice.lines.append(InvoiceLine(position=position, field_meta=meta, **values))
    invoice.status = "needs_review"
    session.flush()
    run_checks(session, invoice, settings, actor)


def _fail(session: Session, invoice_id: int, code: str, message: str) -> None:
    invoice = session.get_one(Invoice, invoice_id)
    invoice.status = "processing_failed"
    invoice.failure_code = code
    invoice.failure_message = message
    audit.record(
        session, "processing.failed", audit.SYSTEM, entity_id=invoice.id,
        code=code, message=message,
    )
    session.commit()


def recover_interrupted(session: Session) -> int:
    """Release invoices left mid-way when the application last stopped."""
    stuck = session.scalars(
        select(Invoice.id).where(Invoice.status.in_(["uploaded", "processing"]))
    ).all()
    for invoice_id in stuck:
        _fail(
            session, invoice_id, "INTERRUPTED",
            "Processing stopped before it finished. You can try again.",
        )
    return len(stuck)
