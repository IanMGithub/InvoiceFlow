"""Invoices, exceptions, decisions and history.

The prototype's results never stored amounts or line items, so they cannot
become invoices. Their two tables stay as they are, as read-only history.
"""

from decimal import Decimal

import sqlalchemy as sa
from alembic import op

from app.domain.normalize import format_number, reference_key, vendor_key

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

INSERT_ONLY = ("extraction_runs", "check_runs", "decisions", "audit_events")


def upgrade():
    _upgrade_vendors()
    _upgrade_purchase_orders()
    _create_invoice_tables()
    for table in INSERT_ONLY:
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER {table}_no_{action.lower()} "
                f"BEFORE {action} ON {table} "
                f"BEGIN SELECT RAISE(ABORT, '{table} is insert-only'); END"
            )


def _upgrade_vendors():
    op.add_column("vendors", sa.Column("email", sa.String))
    op.add_column("vendors", sa.Column("address", sa.String))
    op.create_index("ix_vendors_normalized_name", "vendors", ["normalized_name"])
    bind = op.get_bind()
    for vendor_id, name in bind.execute(sa.text("SELECT id, name FROM vendors")).all():
        bind.execute(
            sa.text("UPDATE vendors SET normalized_name = :key WHERE id = :id"),
            {"key": vendor_key(name) or name, "id": vendor_id},
        )


def _upgrade_purchase_orders():
    bind = op.get_bind()
    op.add_column("purchase_orders", sa.Column("po_number_key", sa.String))
    op.add_column("purchase_orders", sa.Column("order_date", sa.Date))
    op.add_column(
        "purchase_orders",
        sa.Column("status", sa.String, nullable=False, server_default="open"),
    )
    rows = bind.execute(sa.text("SELECT id, po_number FROM purchase_orders")).all()
    used = set()
    for po_id, number in rows:
        key = reference_key(number) or f"id{po_id}"
        if key in used:  # PO-1 and PO1 were both allowed before
            key = f"{key}#{po_id}"
        used.add(key)
        bind.execute(
            sa.text("UPDATE purchase_orders SET po_number_key = :key WHERE id = :id"),
            {"key": key, "id": po_id},
        )
    with op.batch_alter_table("purchase_orders") as batch:
        batch.alter_column("po_number_key", existing_type=sa.String, nullable=False)
        batch.create_unique_constraint("uq_po_number_key", ["po_number_key"])

    op.add_column("purchase_order_lines", sa.Column("unit_price", sa.String))
    lines = bind.execute(
        sa.text("SELECT id, unit_price_cents FROM purchase_order_lines")
    ).all()
    for line_id, cents in lines:
        bind.execute(
            sa.text("UPDATE purchase_order_lines SET unit_price = :price WHERE id = :id"),
            {"price": format_number(Decimal(cents) / 100), "id": line_id},
        )
    with op.batch_alter_table("purchase_order_lines") as batch:
        batch.alter_column("unit_price", existing_type=sa.String, nullable=False)
        batch.alter_column(
            "quantity", existing_type=sa.Integer, type_=sa.String, nullable=False
        )
        batch.drop_column("unit_price_cents")


def _created_at():
    return sa.Column("created_at", sa.DateTime, nullable=False)


def _create_invoice_tables():
    op.create_table(
        "documents",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("sha256", sa.String, nullable=False, unique=True),
        sa.Column("storage_key", sa.String, nullable=False, unique=True),
        sa.Column("original_name", sa.String, nullable=False),
        sa.Column("media_type", sa.String, nullable=False),
        sa.Column("size_bytes", sa.Integer, nullable=False),
        sa.Column("source_type", sa.String, nullable=False),
        _created_at(),
    )
    text_columns = (
        "vendor_match", "vendor_name", "vendor_name_key", "vendor_address",
        "vendor_contact", "invoice_number", "invoice_number_key", "po_number",
        "currency", "payment_terms", "failure_code", "failure_message",
    )
    cents_columns = ("subtotal_cents", "tax_cents", "other_charges_cents", "total_cents")
    op.create_table(
        "invoices",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "document_id", sa.Integer, sa.ForeignKey("documents.id"), nullable=False, unique=True
        ),
        sa.Column("vendor_id", sa.Integer, sa.ForeignKey("vendors.id")),
        sa.Column("purchase_order_id", sa.Integer, sa.ForeignKey("purchase_orders.id")),
        *(sa.Column(name, sa.String) for name in text_columns),
        *(sa.Column(name, sa.Integer) for name in cents_columns),
        sa.Column("invoice_date", sa.Date),
        sa.Column("due_date", sa.Date),
        sa.Column("field_meta", sa.JSON, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        _created_at(),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )
    op.create_index(
        "ix_invoices_vendor_number", "invoices", ["vendor_id", "invoice_number_key"]
    )
    op.create_index("ix_invoices_status", "invoices", ["status"])
    op.create_index("ix_invoices_purchase_order", "invoices", ["purchase_order_id"])
    op.create_index("ix_invoices_vendor_name_key", "invoices", ["vendor_name_key"])

    op.create_table(
        "invoice_lines",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_id", sa.Integer, sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("item_code", sa.String),
        sa.Column("description", sa.String),
        sa.Column("quantity", sa.String),
        sa.Column("unit_price", sa.String),
        sa.Column("total_cents", sa.Integer),
        sa.Column(
            "purchase_order_line_id", sa.Integer, sa.ForeignKey("purchase_order_lines.id")
        ),
        sa.Column("match_method", sa.String),
        sa.Column("field_meta", sa.JSON, nullable=False),
    )
    op.create_index("ix_invoice_lines_invoice_id", "invoice_lines", ["invoice_id"])
    op.create_index(
        "ix_invoice_lines_purchase_order_line_id",
        "invoice_lines",
        ["purchase_order_line_id"],
    )

    op.create_table(
        "extraction_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_id", sa.Integer, sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("provider", sa.String, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("output", sa.JSON),
        sa.Column("error_code", sa.String),
        sa.Column("error_message", sa.String),
        _created_at(),
    )
    op.create_table(
        "check_runs",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_id", sa.Integer, sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("invoice_version", sa.Integer, nullable=False),
        sa.Column("findings", sa.JSON, nullable=False),
        _created_at(),
    )
    op.create_table(
        "exceptions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_id", sa.Integer, sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("fingerprint", sa.String, nullable=False),
        sa.Column("code", sa.String, nullable=False),
        sa.Column("category", sa.String, nullable=False),
        sa.Column("severity", sa.String, nullable=False),
        sa.Column("waivable", sa.Boolean, nullable=False),
        sa.Column("field", sa.String),
        sa.Column("line_position", sa.Integer),
        sa.Column("message", sa.String, nullable=False),
        sa.Column("expected", sa.String),
        sa.Column("actual", sa.String),
        sa.Column("recommendation", sa.String),
        sa.Column("basis", sa.String),
        sa.Column("related_invoice_id", sa.Integer, sa.ForeignKey("invoices.id")),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("resolution_note", sa.String),
        sa.Column("resolved_by", sa.String),
        sa.Column("resolved_at", sa.DateTime),
        _created_at(),
        sa.UniqueConstraint(
            "invoice_id", "fingerprint", name="uq_exception_fingerprint"
        ),
    )
    op.create_index("ix_exceptions_status", "exceptions", ["status"])
    op.create_table(
        "decisions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_id", sa.Integer, sa.ForeignKey("invoices.id"), nullable=False),
        sa.Column("invoice_version", sa.Integer, nullable=False),
        sa.Column("action", sa.String, nullable=False),
        sa.Column("actor", sa.String, nullable=False),
        sa.Column("reason", sa.String),
        sa.Column("snapshot", sa.JSON, nullable=False),
        _created_at(),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("event_type", sa.String, nullable=False),
        sa.Column("entity_type", sa.String, nullable=False),
        sa.Column("entity_id", sa.Integer, nullable=False),
        sa.Column("invoice_id", sa.Integer, sa.ForeignKey("invoices.id")),
        sa.Column("actor", sa.String, nullable=False),
        sa.Column("details", sa.JSON, nullable=False),
        _created_at(),
    )
    for table in INSERT_ONLY:
        op.create_index(f"ix_{table}_invoice_id", table, ["invoice_id"])
