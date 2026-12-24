from fastapi import APIRouter
from sqlalchemy import select

from app.api import schemas, views
from app.api.deps import ActorDep, SessionDep, SettingsDep
from app.errors import NotFound
from app.models import PurchaseOrder, Vendor
from app.services import catalog

router = APIRouter(tags=["purchase orders and vendors"])


@router.get("/vendors")
def list_vendors(session: SessionDep):
    rows = session.scalars(select(Vendor).order_by(Vendor.name))
    return {"vendors": [views.vendor_view(vendor) for vendor in rows]}


@router.post("/vendors", status_code=201)
def create_vendor(
    body: schemas.VendorIn, session: SessionDep, settings: SettingsDep, actor: ActorDep
):
    vendor = catalog.create_vendor(session, settings, actor=actor, **body.model_dump())
    return views.vendor_view(vendor)


@router.get("/purchase-orders")
def list_purchase_orders(session: SessionDep):
    rows = session.scalars(select(PurchaseOrder).order_by(PurchaseOrder.id.desc()))
    return {"purchase_orders": [views.purchase_order_row(session, po) for po in rows]}


@router.post("/purchase-orders", status_code=201)
def create_purchase_order(
    body: schemas.PurchaseOrderIn, session: SessionDep, settings: SettingsDep, actor: ActorDep
):
    po = catalog.create_purchase_order(
        session, settings, actor=actor, po_number=body.po_number, vendor_id=body.vendor_id,
        currency=body.currency, order_date=body.order_date,
        lines=[catalog.NewPoLine(**line.model_dump()) for line in body.lines],
    )
    return views.purchase_order_detail(session, po)


@router.get("/purchase-orders/{po_id}")
def get_purchase_order(po_id: schemas.Id, session: SessionDep):
    po = session.get(PurchaseOrder, po_id)
    if po is None:
        raise NotFound("PO_NOT_FOUND", "This purchase order does not exist.")
    return views.purchase_order_detail(session, po)


@router.patch("/purchase-orders/{po_id}")
def set_status(
    po_id: schemas.Id, body: schemas.PoStatusIn, session: SessionDep,
    settings: SettingsDep, actor: ActorDep,
):
    po = catalog.set_purchase_order_status(session, settings, po_id, body.status, actor)
    return views.purchase_order_detail(session, po)
