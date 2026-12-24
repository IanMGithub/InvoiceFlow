from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import func, select

from app.api import schemas, views
from app.api.deps import SessionDep, SettingsDep
from app.models import AuditEvent, Invoice, InvoiceException

router = APIRouter(tags=["activity"])


def _events(session, limit, before=None, invoice_id=None, event_type=None):
    query = (
        select(AuditEvent, Invoice.invoice_number)
        .outerjoin(Invoice, Invoice.id == AuditEvent.invoice_id)
        .order_by(AuditEvent.id.desc())
    )
    if before is not None:
        query = query.where(AuditEvent.id < before)
    if invoice_id is not None:
        query = query.where(AuditEvent.invoice_id == invoice_id)
    if event_type:
        query = query.where(AuditEvent.event_type.startswith(event_type, autoescape=True))
    return [views.event_view(e, number) for e, number in session.execute(query.limit(limit))]


@router.get("/audit-events")
def audit_events(
    session: SessionDep, invoice_id: schemas.Id | None = None,
    event_type: Annotated[str | None, Query(max_length=50)] = None,
    before: schemas.Id | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    """Newest first. Pass the last id as "before" for the next page."""
    return {"events": _events(session, limit, before, invoice_id, event_type)}


@router.get("/dashboard")
def dashboard(session: SessionDep, settings: SettingsDep):
    by_status = dict(session.execute(
        select(Invoice.status, func.count()).group_by(Invoice.status)
    ).all())
    open_exceptions = dict(session.execute(
        select(InvoiceException.severity, func.count())
        .join(Invoice, Invoice.id == InvoiceException.invoice_id)
        .where(InvoiceException.status == "open", Invoice.status == "needs_review")
        .group_by(InvoiceException.severity)
    ).all())
    blocked = (
        select(InvoiceException.id).where(
            InvoiceException.invoice_id == Invoice.id,
            InvoiceException.status == "open", InvoiceException.severity == "critical",
        ).exists()
    )
    ready = session.scalar(
        select(func.count()).select_from(Invoice)
        .where(Invoice.status == "needs_review", ~blocked)
    )
    waiting = session.scalars(
        select(Invoice).where(Invoice.status.in_(["needs_review", "processing_failed"]))
        .order_by(Invoice.due_date.is_(None), Invoice.due_date, Invoice.id).limit(8)
    )
    return {
        "total": sum(by_status.values()),
        "by_status": by_status,
        "ready_to_approve": ready,
        "open_critical": open_exceptions.get("critical", 0),
        "open_warnings": open_exceptions.get("warning", 0),
        "waiting": [views.invoice_row(invoice) for invoice in waiting],
        "recent_activity": _events(session, 10),
        "extraction_provider": settings.extraction_provider,
    }
