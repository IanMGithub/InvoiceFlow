"""Everything a reviewer can do to an invoice.

Every action first claims the invoice at the version the reviewer was looking
at. The claim is an UPDATE, so the database lets one of two people through.
"""

from dataclasses import dataclass, field

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utc_now
from app.domain.approval import blocking
from app.domain.normalize import vendor_key
from app.domain.vendors import match_vendor
from app.errors import Conflict, Invalid, NotFound
from app.models import (
    Decision, Invoice, InvoiceException, InvoiceLine, PurchaseOrderLine, Vendor,
)
from app.services import audit, loading
from app.services.checks import run_checks
from app.services.snapshot import invoice_snapshot, plain

CORRECTABLE = (
    "vendor_name", "vendor_address", "vendor_contact", "invoice_number",
    "invoice_date", "due_date", "po_number", "subtotal_cents", "tax_cents",
    "other_charges_cents", "total_cents", "currency", "payment_terms",
)
LINE_COLUMNS = ("item_code", "description", "quantity", "unit_price", "total_cents")


@dataclass
class LineChange:
    values: dict
    id: int | None = None  # an existing line, or None for a new one
    po_line_id: int | None = None  # chosen by the reviewer; None matches automatically
    confirmed: bool = False  # the reviewer checked these values against the document


@dataclass
class Changes:
    fields: dict = field(default_factory=dict)
    lines: list[LineChange] | None = None  # the complete new list, if given
    vendor_id: int | None = None
    remember_vendor_name: bool = False


def get_invoice(session: Session, invoice_id: int) -> Invoice:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise NotFound("INVOICE_NOT_FOUND", "This invoice does not exist.")
    return invoice


def claim(
    session: Session, invoice_id: int, version: int, statuses: tuple[str, ...]
) -> Invoice:
    claimed = session.execute(
        update(Invoice)
        .where(
            Invoice.id == invoice_id, Invoice.version == version,
            Invoice.status.in_(statuses),
        )
        .values(version=Invoice.version + 1)
        .execution_options(synchronize_session=False)
    )
    session.expire_all()
    if claimed.rowcount == 1:
        return session.get_one(Invoice, invoice_id)
    session.rollback()
    invoice = get_invoice(session, invoice_id)
    if invoice.status not in statuses:
        raise Conflict(
            "WRONG_STATUS",
            f"This cannot be done while the invoice is {invoice.status.replace('_', ' ')}.",
            {"status": invoice.status},
        )
    raise Conflict(
        "INVOICE_CHANGED",
        "This invoice changed since you opened it. Review the latest version.",
        {"version": invoice.version},
    )


def correct(
    session: Session, settings: Settings, invoice_id: int, version: int,
    changes: Changes, actor: str,
) -> Invoice:
    invoice = claim(session, invoice_id, version, ("needs_review",))
    related = Related()
    related.add(invoice)
    try:
        if changes.vendor_id is not None:
            _choose_vendor(session, invoice, changes, actor)
        _change_fields(session, invoice, changes, actor)
        if changes.lines is not None:
            _change_lines(session, invoice, changes.lines, actor)
        run_checks(session, invoice, settings, actor)
        related.add(invoice)
        session.commit()
    except Exception:
        session.rollback()
        raise
    recheck_waiting(session, settings, None if changes.remember_vendor_name else related)
    return invoice


def _entered(meta: dict | None, actor: str) -> dict:
    """Keep where the value came from, and note that a person settled it."""
    return {
        **(meta or {}), "confidence": "provided", "problem": None,
        "note": f"Entered or confirmed by {actor}.",
    }


def _change_fields(session, invoice, changes: Changes, actor) -> None:
    meta = dict(invoice.field_meta)
    for name, value in changes.fields.items():
        if name not in CORRECTABLE:
            raise Invalid("UNKNOWN_FIELD", f"{name} cannot be changed.")
        before = getattr(invoice, name)
        if value is None and before is None:
            continue
        if before != value:
            audit.record(
                session, "field.corrected", actor, entity_id=invoice.id,
                field=name, before=plain(before), after=plain(value),
            )
            if name == "vendor_name" and changes.vendor_id is None:
                invoice.vendor_match = None
        elif (meta.get(name) or {}).get("confidence") != "provided":
            audit.record(session, "field.confirmed", actor, entity_id=invoice.id,
                         field=name, value=plain(value))
        setattr(invoice, name, value)
        meta[name] = _entered(meta.get(name), actor)
    invoice.field_meta = meta


def _choose_vendor(session, invoice, changes: Changes, actor) -> None:
    vendor = session.get(Vendor, changes.vendor_id)
    if vendor is None:
        raise Invalid("VENDOR_NOT_FOUND", "The chosen vendor does not exist.")
    before = invoice.vendor_id
    invoice.vendor_id, invoice.vendor_match = vendor.id, "manual"
    audit.record(session, "vendor.chosen", actor, entity_id=invoice.id,
                 before=before, after=vendor.id, vendor=vendor.name)
    name = changes.fields.get("vendor_name", invoice.vendor_name)
    owner = match_vendor(name, loading.vendors(session))
    if changes.remember_vendor_name and vendor_key(name) and owner.vendor_id != vendor.id:
        if owner.vendor_id is not None or owner.findings[0].code == "VENDOR_AMBIGUOUS":
            raise Invalid("NAME_IN_USE", f"{name} already belongs to another vendor.")
        vendor.aliases = [*(vendor.aliases or []), name]
        audit.record(session, "vendor.alias_added", actor, entity_type="vendor",
                     entity_id=vendor.id, invoice_id=invoice.id, alias=name)


def _change_lines(session, invoice, new_lines: list[LineChange], actor) -> None:
    before = [_line_values(line) for line in invoice.lines]
    current = {line.id: line for line in invoice.lines}
    kept = set()
    for position, change in enumerate(new_lines, start=1):
        if change.id is None:
            line = InvoiceLine(position=position, field_meta={})
            invoice.lines.append(line)
        elif change.id in current and change.id not in kept:
            line = current[change.id]
            kept.add(change.id)
        else:
            raise Invalid("LINE_NOT_FOUND", "A line on this invoice no longer exists.")
        line.position = position
        meta = dict(line.field_meta or {})
        for name in LINE_COLUMNS:
            value = change.values.get(name)
            # An unreadable value left blank stays reported. It can be
            # filled in, or accepted with a reason, but not cleared by accident.
            settled = value is not None and (
                change.confirmed or (meta.get(name) or {}).get("problem")
            )
            if getattr(line, name) != value or settled:
                setattr(line, name, value)
                meta[name] = _entered(meta.get(name), actor)
        line.field_meta = meta
        if change.po_line_id is None:
            line.purchase_order_line_id = line.match_method = None
        else:
            if session.get(PurchaseOrderLine, change.po_line_id) is None:
                raise Invalid("PO_LINE_NOT_FOUND", "The chosen PO line does not exist.")
            line.purchase_order_line_id, line.match_method = change.po_line_id, "manual"
    for line_id, line in current.items():
        if line_id not in kept:
            invoice.lines.remove(line)
    session.flush()
    session.expire(invoice, ["lines"])
    after = [_line_values(line) for line in invoice.lines]
    if before != after:
        audit.record(session, "lines.corrected", actor, entity_id=invoice.id,
                     before=before, after=after)


def _line_values(line: InvoiceLine) -> dict:
    values = {name: plain(getattr(line, name)) for name in LINE_COLUMNS}
    values["po_line_id"] = (
        line.purchase_order_line_id if line.match_method == "manual" else None
    )
    return values


def accept_exception(
    session: Session, exception_id: int, version: int, reason: str, actor: str
) -> Invoice:
    """Leave the problem as it is, on the record, for a stated reason."""
    exception = session.get(InvoiceException, exception_id)
    if exception is None:
        raise NotFound("EXCEPTION_NOT_FOUND", "This exception does not exist.")
    invoice = claim(session, exception.invoice_id, version, ("needs_review",))
    exception = session.get_one(InvoiceException, exception_id)
    if exception.status != "open":
        session.rollback()
        raise Conflict("ALREADY_RESOLVED", "This exception is already resolved.")
    if not exception.waivable:
        session.rollback()
        raise Conflict(
            "MUST_BE_FIXED",
            "This problem cannot be accepted. Correct the invoice, or reject it.",
        )
    exception.status = "accepted"
    exception.resolution_note = reason
    exception.resolved_by = actor
    exception.resolved_at = utc_now()
    audit.record(
        session, "exception.accepted", actor, entity_type="exception",
        entity_id=exception.id, invoice_id=invoice.id, code=exception.code,
        message=exception.message, reason=reason,
    )
    session.commit()
    return invoice


def approve(
    session: Session, settings: Settings, invoice_id: int, version: int,
    actor: str, note: str | None = None,
) -> Invoice:
    """Approve, after running every check again on current data.

    Another invoice may have been approved since this one was last checked,
    using up the PO or making this one a duplicate.
    """
    invoice = claim(session, invoice_id, version, ("needs_review",))
    run_checks(session, invoice, settings, actor)
    session.expire(invoice, ["exceptions"])
    unresolved = blocking(invoice.exceptions)
    if unresolved:
        audit.record(
            session, "approval.refused", actor, entity_id=invoice.id,
            codes=[exception.code for exception in unresolved],
        )
        session.commit()  # keep what the fresh checks found
        raise Conflict(
            "APPROVAL_BLOCKED",
            f"{len(unresolved)} critical exception(s) must be resolved first.",
            {
                "version": invoice.version,
                "exceptions": [
                    {"id": e.id, "code": e.code, "message": e.message} for e in unresolved
                ],
            },
        )
    _decide(session, invoice, "approved", actor, note)
    session.commit()
    recheck_waiting(session, settings, Related(invoice))
    return invoice


def reject(
    session: Session, settings: Settings, invoice_id: int, version: int,
    actor: str, reason: str,
) -> Invoice:
    invoice = claim(session, invoice_id, version, ("needs_review", "processing_failed"))
    _decide(session, invoice, "rejected", actor, reason)
    session.commit()
    recheck_waiting(session, settings, Related(invoice))
    return invoice


def reopen(
    session: Session, settings: Settings, invoice_id: int, version: int,
    actor: str, reason: str,
) -> Invoice:
    """Undo a rejection. The rejection itself stays in the history."""
    invoice = claim(session, invoice_id, version, ("rejected",))
    if invoice.failure_code:
        _decide(session, invoice, "reopened", actor, reason, status="processing_failed")
    else:
        _decide(session, invoice, "reopened", actor, reason, status="needs_review")
        run_checks(session, invoice, settings, actor)
    session.commit()
    recheck_waiting(session, settings, Related(invoice))
    return invoice


def add_note(session: Session, invoice_id: int, note: str, actor: str) -> Invoice:
    invoice = get_invoice(session, invoice_id)
    audit.record(session, "invoice.note_added", actor, entity_id=invoice.id, note=note)
    session.commit()
    return invoice


def _decide(session, invoice, action, actor, reason, status=None) -> None:
    session.add(Decision(
        invoice_id=invoice.id, invoice_version=invoice.version, action=action,
        actor=actor, reason=reason, snapshot=invoice_snapshot(invoice),
    ))
    invoice.status = status or action
    audit.record(session, f"invoice.{action}", actor, entity_id=invoice.id, reason=reason)


class Related:
    """What links an invoice to others: its order, its vendor and its vendor's name."""

    def __init__(self, invoice: Invoice | None = None, purchase_order_id: int | None = None):
        self.orders = {purchase_order_id} - {None}
        self.vendors: set[int] = set()
        self.names: set[str] = set()
        if invoice is not None:
            self.add(invoice)

    def add(self, invoice: Invoice) -> None:
        self.orders |= {invoice.purchase_order_id} - {None}
        self.vendors |= {invoice.vendor_id} - {None}
        self.names |= {invoice.vendor_name_key} - {None}


def recheck_waiting(session: Session, settings: Settings, related: Related | None) -> None:
    """Refresh waiting invoices whose results may have changed. None means all."""
    # Takes the write lock first, so nobody decides on one of them meanwhile.
    session.execute(update(Invoice).where(Invoice.id == 0).values(version=0))
    session.expire_all()
    query = select(Invoice).where(Invoice.status == "needs_review").order_by(Invoice.id)
    if related is not None:
        query = query.where(or_(
            Invoice.purchase_order_id.in_(related.orders),
            Invoice.vendor_id.in_(related.vendors),
            Invoice.vendor_name_key.in_(related.names),
        ))
    for invoice in session.scalars(query).all():
        run_checks(session, invoice, settings, audit.SYSTEM, only_if_changed=True)
    session.commit()
