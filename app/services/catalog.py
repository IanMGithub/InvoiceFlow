"""Vendors and purchase orders."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.domain.normalize import reference_key, to_cents, vendor_key
from app.errors import Conflict, Invalid, NotFound
from app.models import PurchaseOrder, PurchaseOrderLine, Vendor
from app.services import audit
from app.services.review import Related, recheck_waiting

LARGEST_TOTAL_CENTS = 10**14


@dataclass
class NewPoLine:
    item_code: str
    description: str
    quantity: Decimal
    unit_price: Decimal


def create_vendor(
    session: Session, settings: Settings, *, name: str, actor: str,
    vendor_code: str | None = None, aliases: list[str] | None = None,
    email: str | None = None, address: str | None = None,
) -> Vendor:
    key = vendor_key(name)
    if key is None:
        raise Invalid("INVALID_NAME", "Enter a vendor name.")
    wanted = {key, *map(vendor_key, aliases or [])}
    for vendor in session.scalars(select(Vendor)):
        if wanted & {vendor_key(vendor.name), *map(vendor_key, vendor.aliases or [])}:
            raise Conflict("VENDOR_EXISTS", f"{vendor.name} already uses this name.",
                           {"vendor_id": vendor.id})
    if vendor_code is None:
        number = (session.scalar(select(func.max(Vendor.id))) or 0) + 1
        used = set(session.scalars(select(Vendor.vendor_code)))
        while f"VENDOR-{number:03d}" in used:
            number += 1
        vendor_code = f"VENDOR-{number:03d}"
    if session.scalar(select(Vendor).where(Vendor.vendor_code == vendor_code)):
        raise Conflict("VENDOR_CODE_EXISTS", f"{vendor_code} is already in use.")
    vendor = Vendor(vendor_code=vendor_code, name=name, normalized_name=key,
                    aliases=aliases or [], email=email, address=address)
    session.add(vendor)
    session.flush()
    audit.record(session, "vendor.created", actor, entity_type="vendor",
                 entity_id=vendor.id, name=name)
    session.commit()
    recheck_waiting(session, settings, None)
    return vendor


def create_purchase_order(
    session: Session, settings: Settings, *, po_number: str, vendor_id: int,
    currency: str, lines: list[NewPoLine], actor: str, order_date: date | None = None,
) -> PurchaseOrder:
    key = reference_key(po_number)
    if key is None:
        raise Invalid("INVALID_PO_NUMBER", "Enter a PO number with letters or digits.")
    if session.get(Vendor, vendor_id) is None:
        raise Invalid("VENDOR_NOT_FOUND", "The chosen vendor does not exist.")
    if session.scalar(select(PurchaseOrder).where(PurchaseOrder.po_number_key == key)):
        raise Conflict("PO_EXISTS", f"{po_number} already exists.")
    codes = [reference_key(line.item_code) or line.item_code for line in lines]
    if len(set(codes)) != len(codes):
        raise Invalid("DUPLICATE_ITEM_CODE", "Each item code can appear only once.")
    totals = [to_cents(line.quantity * line.unit_price) for line in lines]
    if sum(totals) > LARGEST_TOTAL_CENTS:
        raise Invalid("TOTAL_TOO_LARGE", "The order total is too large.")
    po = PurchaseOrder(
        po_number=po_number, po_number_key=key, vendor_id=vendor_id, currency=currency,
        order_date=order_date, status="open", total_cents=sum(totals),
        lines=[
            PurchaseOrderLine(
                item_code=line.item_code, description=line.description,
                quantity=line.quantity, unit_price=line.unit_price, line_total_cents=total,
            )
            for line, total in zip(lines, totals)
        ],
    )
    session.add(po)
    session.flush()
    audit.record(session, "purchase_order.created", actor, entity_type="purchase_order",
                 entity_id=po.id, po_number=po_number, total_cents=po.total_cents)
    session.commit()
    recheck_waiting(session, settings, None)
    return po


def set_purchase_order_status(
    session: Session, settings: Settings, po_id: int, status: str, actor: str
) -> PurchaseOrder:
    po = session.get(PurchaseOrder, po_id)
    if po is None:
        raise NotFound("PO_NOT_FOUND", "This purchase order does not exist.")
    if po.status != status:
        audit.record(session, "purchase_order.status_changed", actor,
                     entity_type="purchase_order", entity_id=po.id,
                     po_number=po.po_number, before=po.status, after=status)
        po.status = status
        session.commit()
        recheck_waiting(session, settings, Related(purchase_order_id=po.id))
    return po
