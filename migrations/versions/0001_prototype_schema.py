"""The prototype's tables, created or repaired.

Databases made before migrations existed have some or all of these tables.
Early ones also have invoice_number NOT NULL, which later code did not expect.
"""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = {
    "vendors": lambda: (
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("vendor_code", sa.String, nullable=False, unique=True),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("normalized_name", sa.String, nullable=False),
        sa.Column("aliases", sa.JSON, nullable=False),
    ),
    "purchase_orders": lambda: (
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("vendor_id", sa.Integer, sa.ForeignKey("vendors.id"), nullable=False),
        sa.Column("po_number", sa.String, nullable=False, unique=True),
        sa.Column("currency", sa.String, nullable=False),
        sa.Column("total_cents", sa.Integer, nullable=False),
    ),
    "purchase_order_lines": lambda: (
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "purchase_order_id", sa.Integer, sa.ForeignKey("purchase_orders.id"), nullable=False
        ),
        sa.Column("item_code", sa.String, nullable=False),
        sa.Column("description", sa.String, nullable=False),
        sa.Column("quantity", sa.Integer, nullable=False),
        sa.Column("unit_price_cents", sa.Integer, nullable=False),
        sa.Column("line_total_cents", sa.Integer, nullable=False),
        sa.UniqueConstraint("purchase_order_id", "item_code", name="uq_po_item_code"),
    ),
    "invoice_processing_results": lambda: (
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("invoice_number", sa.String),
        sa.Column("vendor_id", sa.Integer, sa.ForeignKey("vendors.id")),
        sa.Column("purchase_order_id", sa.Integer, sa.ForeignKey("purchase_orders.id")),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("issues", sa.JSON, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False),
    ),
    "invoice_sources": lambda: (
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("source_type", sa.String, nullable=False),
        sa.Column("source_reference", sa.String, nullable=False),
        sa.Column("content_hash", sa.String, nullable=False, unique=True),
        sa.Column("invoice_number", sa.String),
        sa.Column("status", sa.String, nullable=False),
        sa.Column(
            "processing_result_id", sa.Integer, sa.ForeignKey("invoice_processing_results.id")
        ),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    ),
}


def upgrade():
    inspector = sa.inspect(op.get_bind())
    existing = set(inspector.get_table_names())
    for name, columns in TABLES.items():
        if name not in existing:
            op.create_table(name, *columns())

    if "invoice_processing_results" in existing:
        columns = inspector.get_columns("invoice_processing_results")
        number = next(c for c in columns if c["name"] == "invoice_number")
        if not number["nullable"]:
            with op.batch_alter_table("invoice_processing_results") as batch:
                batch.alter_column(
                    "invoice_number", existing_type=sa.String, nullable=True
                )
