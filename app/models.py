"""Database tables.

Mutable: invoices, invoice_lines and exceptions hold the current state.
Insert-only: extraction_runs, check_runs, decisions and audit_events hold
history. Database triggers (see migrations) reject changes to those four.
"""

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, ForeignKey, Index, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base, DecimalText, UtcDateTime, utc_now

INSERT_ONLY_TABLES = ("extraction_runs", "check_runs", "decisions", "audit_events")


class Vendor(Base):
    __tablename__ = "vendors"

    id: Mapped[int] = mapped_column(primary_key=True)
    vendor_code: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    normalized_name: Mapped[str] = mapped_column(index=True)
    aliases: Mapped[list[str]] = mapped_column(JSON)
    email: Mapped[str | None]
    address: Mapped[str | None]


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"

    id: Mapped[int] = mapped_column(primary_key=True)
    vendor_id: Mapped[int] = mapped_column(ForeignKey("vendors.id"))
    po_number: Mapped[str] = mapped_column(unique=True)
    # Normalized for lookup, so "po 1001" finds "PO-1001".
    po_number_key: Mapped[str] = mapped_column(unique=True)
    currency: Mapped[str]
    total_cents: Mapped[int]
    order_date: Mapped[date | None]
    status: Mapped[str] = mapped_column(default="open")

    vendor: Mapped[Vendor] = relationship()
    lines: Mapped[list["PurchaseOrderLine"]] = relationship(
        order_by="PurchaseOrderLine.id", cascade="all, delete-orphan"
    )


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    __table_args__ = (
        UniqueConstraint("purchase_order_id", "item_code", name="uq_po_item_code"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    purchase_order_id: Mapped[int] = mapped_column(ForeignKey("purchase_orders.id"))
    item_code: Mapped[str]
    description: Mapped[str]
    quantity: Mapped[Decimal] = mapped_column(DecimalText)
    unit_price: Mapped[Decimal] = mapped_column(DecimalText)
    line_total_cents: Mapped[int]


class Document(Base):
    """An original file exactly as received. One row per distinct content."""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    sha256: Mapped[str] = mapped_column(unique=True)
    storage_key: Mapped[str] = mapped_column(unique=True)
    original_name: Mapped[str]
    media_type: Mapped[str]
    size_bytes: Mapped[int]
    source_type: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        Index("ix_invoices_vendor_number", "vendor_id", "invoice_number_key"),
        Index("ix_invoices_status", "status"),
        Index("ix_invoices_purchase_order", "purchase_order_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), unique=True)
    vendor_id: Mapped[int | None] = mapped_column(ForeignKey("vendors.id"))
    # "auto" is recalculated on every check; "manual" is a reviewer's choice.
    vendor_match: Mapped[str | None]
    purchase_order_id: Mapped[int | None] = mapped_column(
        ForeignKey("purchase_orders.id")
    )

    vendor_name: Mapped[str | None]
    vendor_name_key: Mapped[str | None] = mapped_column(index=True)
    vendor_address: Mapped[str | None]
    vendor_contact: Mapped[str | None]
    invoice_number: Mapped[str | None]
    invoice_number_key: Mapped[str | None]
    invoice_date: Mapped[date | None]
    due_date: Mapped[date | None]
    po_number: Mapped[str | None]
    subtotal_cents: Mapped[int | None]
    tax_cents: Mapped[int | None]
    other_charges_cents: Mapped[int | None]
    total_cents: Mapped[int | None]
    currency: Mapped[str | None]
    payment_terms: Mapped[str | None]

    # Per field: original text, page, position, confidence and any note.
    field_meta: Mapped[dict] = mapped_column(JSON, default=dict)

    status: Mapped[str] = mapped_column(default="uploaded")
    failure_code: Mapped[str | None]
    failure_message: Mapped[str | None]
    # Increases with every change, so stale edits and approvals are refused.
    version: Mapped[int] = mapped_column(default=1)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, default=utc_now, onupdate=utc_now
    )

    document: Mapped[Document] = relationship()
    vendor: Mapped[Vendor | None] = relationship()
    purchase_order: Mapped[PurchaseOrder | None] = relationship()
    lines: Mapped[list["InvoiceLine"]] = relationship(
        order_by="InvoiceLine.position", cascade="all, delete-orphan"
    )
    exceptions: Mapped[list["InvoiceException"]] = relationship(
        order_by="InvoiceException.id",
        foreign_keys="InvoiceException.invoice_id",
    )


class InvoiceLine(Base):
    __tablename__ = "invoice_lines"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    position: Mapped[int]
    item_code: Mapped[str | None]
    description: Mapped[str | None]
    quantity: Mapped[Decimal | None] = mapped_column(DecimalText)
    unit_price: Mapped[Decimal | None] = mapped_column(DecimalText)
    total_cents: Mapped[int | None]
    purchase_order_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("purchase_order_lines.id"), index=True
    )
    # item_code, description, manual or suggested. Null when not linked.
    match_method: Mapped[str | None]
    field_meta: Mapped[dict] = mapped_column(JSON, default=dict)


class ExtractionRun(Base):
    __tablename__ = "extraction_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    provider: Mapped[str]
    status: Mapped[str]
    output: Mapped[dict | None] = mapped_column(JSON)
    error_code: Mapped[str | None]
    error_message: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)


class CheckRun(Base):
    __tablename__ = "check_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    invoice_version: Mapped[int]
    findings: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)


class InvoiceException(Base):
    """A problem somebody has to deal with, stable across repeated checks."""

    __tablename__ = "exceptions"
    __table_args__ = (
        UniqueConstraint("invoice_id", "fingerprint", name="uq_exception_fingerprint"),
        Index("ix_exceptions_status", "status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"))
    fingerprint: Mapped[str]
    code: Mapped[str]
    category: Mapped[str]
    severity: Mapped[str]
    waivable: Mapped[bool]
    field: Mapped[str | None]
    line_position: Mapped[int | None]
    message: Mapped[str]
    expected: Mapped[str | None]
    actual: Mapped[str | None]
    recommendation: Mapped[str | None]
    # The facts it was judged on. If they change, an acceptance no longer holds.
    basis: Mapped[str | None]
    related_invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id"))
    # open, accepted (by a person) or fixed (no longer found by the checks)
    status: Mapped[str] = mapped_column(default="open")
    resolution_note: Mapped[str | None]
    resolved_by: Mapped[str | None]
    resolved_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)


class Decision(Base):
    __tablename__ = "decisions"

    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("invoices.id"), index=True)
    invoice_version: Mapped[int]
    action: Mapped[str]
    actor: Mapped[str]
    reason: Mapped[str | None]
    # What was approved or rejected, as it looked at that moment.
    snapshot: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    event_type: Mapped[str]
    entity_type: Mapped[str]
    entity_id: Mapped[int]
    invoice_id: Mapped[int | None] = mapped_column(
        ForeignKey("invoices.id"), index=True
    )
    actor: Mapped[str]
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime, default=utc_now)
