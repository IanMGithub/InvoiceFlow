"""Read database rows into the plain data the rules work with."""

import re
from decimal import Decimal

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.domain.normalize import reference_key
from app.domain.types import (
    InvoiceData, LineData, OtherInvoice, PoData, PoLineData, VendorData,
)
from app.models import Invoice, InvoiceLine, PurchaseOrder, Vendor


def invoice_data(invoice: Invoice) -> InvoiceData:
    return InvoiceData(
        invoice_number=invoice.invoice_number,
        vendor_name=invoice.vendor_name,
        invoice_date=invoice.invoice_date,
        due_date=invoice.due_date,
        po_number=invoice.po_number,
        subtotal_cents=invoice.subtotal_cents,
        tax_cents=invoice.tax_cents,
        other_charges_cents=invoice.other_charges_cents,
        total_cents=invoice.total_cents,
        currency=invoice.currency,
        meta=invoice.field_meta or {},
        lines=[
            LineData(
                position=line.position,
                item_code=line.item_code,
                description=line.description,
                quantity=line.quantity,
                unit_price=line.unit_price,
                total_cents=line.total_cents,
                meta=line.field_meta or {},
                manual_po_line_id=(
                    line.purchase_order_line_id if line.match_method == "manual" else None
                ),
            )
            for line in invoice.lines
        ],
    )


def vendors(session: Session) -> list[VendorData]:
    return [
        VendorData(vendor.id, vendor.name, vendor.aliases or [])
        for vendor in session.scalars(select(Vendor))
    ]


def find_purchase_order(session: Session, number: str | None) -> PurchaseOrder | None:
    key = reference_key(number)
    if key is None:
        return None
    exact = session.scalar(select(PurchaseOrder).where(PurchaseOrder.po_number_key == key))
    if exact:
        return exact
    # Invoices often print "1001" for PO-1001. Accept that only if unambiguous.
    bare = re.sub(r"^po(?=\d)", "", key)
    matches = session.scalars(
        select(PurchaseOrder).where(PurchaseOrder.po_number_key.in_([bare, f"po{bare}"]))
    ).all()
    return matches[0] if len(matches) == 1 else None


def purchase_order_data(
    session: Session, po: PurchaseOrder, excluding_invoice_id: int | None = None
) -> PoData:
    """The PO, with what approved invoices have billed against it so far."""
    others = session.scalars(
        select(Invoice).where(
            Invoice.purchase_order_id == po.id,
            Invoice.id != (excluding_invoice_id or 0),
            Invoice.status.in_(["approved", "needs_review"]),
        ).order_by(Invoice.id)
    ).all()
    approved = [invoice for invoice in others if invoice.status == "approved"]

    countable = [i for i in approved if i.currency is None or i.currency == po.currency]
    uncounted = {i.id for i in approved} - {i.id for i in countable}
    billed: dict[int, Decimal] = {}
    if approved:
        for line in session.scalars(
            select(InvoiceLine).where(
                InvoiceLine.invoice_id.in_([invoice.id for invoice in approved]),
                InvoiceLine.purchase_order_line_id.is_not(None),
            )
        ):
            if line.quantity is None:
                uncounted.add(line.invoice_id)
            total = billed.get(line.purchase_order_line_id, Decimal(0))
            billed[line.purchase_order_line_id] = total + (line.quantity or 0)

    return PoData(
        id=po.id, po_number=po.po_number, vendor_id=po.vendor_id,
        vendor_name=po.vendor.name, currency=po.currency,
        total_cents=po.total_cents, status=po.status,
        billed_cents=sum(invoice_data(invoice).goods_cents or 0 for invoice in countable),
        uncounted_invoice_ids=sorted(uncounted),
        pending_invoice_ids=[i.id for i in others if i.status == "needs_review"],
        lines=[
            PoLineData(
                id=line.id, item_code=line.item_code, description=line.description,
                quantity=line.quantity, unit_price=line.unit_price,
                billed_quantity=billed.get(line.id, Decimal(0)),
            )
            for line in po.lines
        ],
    )


def possible_duplicates(session: Session, invoice: Invoice) -> list[OtherInvoice]:
    """Invoices this one might repeat: earlier ones, and any already approved.

    A later unapproved copy is not listed, so only the copy is flagged.
    """
    same_vendor = []
    if invoice.vendor_id is not None:
        same_vendor.append(Invoice.vendor_id == invoice.vendor_id)
    if invoice.vendor_name_key is not None:
        same_vendor.append(Invoice.vendor_name_key == invoice.vendor_name_key)
    if not same_vendor:
        return []
    rows = session.scalars(
        select(Invoice).where(
            Invoice.id != invoice.id,
            Invoice.status.in_(["needs_review", "approved"]),
            or_(Invoice.id < invoice.id, Invoice.status == "approved"),
            or_(*same_vendor),
        ).order_by(Invoice.id)
    )
    return [
        OtherInvoice(
            id=row.id, vendor_id=row.vendor_id, vendor_key=row.vendor_name_key,
            number=row.invoice_number, number_key=row.invoice_number_key,
            invoice_date=row.invoice_date, total_cents=row.total_cents, status=row.status,
        )
        for row in rows
    ]
