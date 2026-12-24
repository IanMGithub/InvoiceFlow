from sqlalchemy.orm import Session

from app.models import AuditEvent

SYSTEM = "system"


def record(
    session: Session, event_type: str, actor: str, *,
    entity_type: str = "invoice", entity_id: int,
    invoice_id: int | None = None, **details,
) -> None:
    """Add an event to the current transaction, so it is saved with the change."""
    if entity_type == "invoice":
        invoice_id = entity_id
    session.add(AuditEvent(
        event_type=event_type, actor=actor, entity_type=entity_type,
        entity_id=entity_id, invoice_id=invoice_id, details=details,
    ))
