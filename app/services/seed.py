import json
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import PurchaseOrder, Vendor
from app.services import catalog


def seed_reference_data(
    session: Session, settings: Settings, fixtures: Path, actor: str = "seed script"
) -> list[str]:
    """Add the sample vendors and purchase orders that are not there yet."""
    added = []
    ids = {vendor.vendor_code: vendor.id for vendor in session.scalars(select(Vendor))}
    for data in json.loads((fixtures / "vendors.json").read_text(encoding="utf-8")):
        if data["vendor_code"] not in ids:
            vendor = catalog.create_vendor(session, settings, actor=actor, **data)
            ids[vendor.vendor_code] = vendor.id
            added.append(vendor.name)

    known = set(session.scalars(select(PurchaseOrder.po_number)))
    for data in json.loads((fixtures / "purchase_orders.json").read_text(encoding="utf-8")):
        if data["po_number"] not in known:
            po = catalog.create_purchase_order(
                session, settings, actor=actor, po_number=data["po_number"],
                vendor_id=ids[data["vendor_code"]], currency=data["currency"],
                lines=[
                    catalog.NewPoLine(
                        line["item_code"], line["description"], Decimal(line["quantity"]),
                        Decimal(line["unit_price_cents"]) / 100,
                    )
                    for line in data["line_items"]
                ],
            )
            added.append(po.po_number)
    return added
