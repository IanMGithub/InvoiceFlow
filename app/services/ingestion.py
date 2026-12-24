"""Accept a document from any source and give it an invoice record.

A new source (email, cloud storage) only has to call ingest_pdf with its own
source_type.
"""

import hashlib
import json
from collections.abc import Sequence
from pathlib import PurePosixPath, PureWindowsPath

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.errors import TooLarge, UnsupportedFile
from app.extraction.base import ExtractionProvider
from app.extraction.document import looks_like_pdf
from app.models import Document, Invoice
from app.services import audit
from app.services.processing import process_document
from app.storage import FileStorage


def ingest_pdf(
    session: Session, settings: Settings, storage: FileStorage,
    providers: Sequence[ExtractionProvider], *,
    file_name: str, data: bytes, actor: str, source_type: str = "upload",
) -> tuple[Invoice, bool]:
    """Return the invoice, and whether it is new."""
    if len(data) > settings.max_pdf_bytes:
        raise TooLarge(
            "FILE_TOO_LARGE",
            f"The file is larger than {settings.max_pdf_bytes // (1024 * 1024)} MB.",
        )
    if not looks_like_pdf(data):
        raise UnsupportedFile("NOT_A_PDF", "This file is not a PDF.")
    invoice, created = _register(
        session, storage, file_name, data, "pdf", "application/pdf", source_type, actor
    )
    if created:
        invoice = process_document(session, invoice.id, settings, storage, providers, actor)
    return invoice, created


def ingest_structured(
    session: Session, settings: Settings, storage: FileStorage, *,
    payload: dict, name: str, actor: str, source_type: str,
) -> tuple[Invoice, bool]:
    """Accept invoice data that is already structured. No extraction is needed."""
    data = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    invoice, created = _register(
        session, storage, name, data, "json", "application/json", source_type, actor
    )
    if created:
        invoice = process_document(session, invoice.id, settings, storage, [], actor)
    return invoice, created


def _register(session, storage, name, data, extension, media_type, source_type, actor):
    digest = hashlib.sha256(data).hexdigest()
    existing = _by_digest(session, digest)
    if existing is None:
        document = Document(
            sha256=digest, storage_key=storage.save(digest, extension, data),
            original_name=_display_name(name), media_type=media_type,
            size_bytes=len(data), source_type=source_type,
        )
        invoice = Invoice(document=document, status="uploaded", version=1, field_meta={})
        session.add(invoice)
        try:
            session.flush()
            audit.record(
                session, "invoice.received", actor, entity_id=invoice.id,
                file=document.original_name, source=source_type,
            )
            session.commit()
            return invoice, True
        except IntegrityError:  # the same file arrived twice at the same moment
            session.rollback()
            existing = _by_digest(session, digest)
            if existing is None:
                raise
    audit.record(
        session, "invoice.resubmitted", actor, entity_id=existing.id,
        file=_display_name(name), source=source_type,
    )
    session.commit()
    return existing, False


def _by_digest(session: Session, digest: str) -> Invoice | None:
    return session.scalar(
        select(Invoice).join(Document).where(Document.sha256 == digest)
    )


def _display_name(name: str) -> str:
    """For display only. Files are stored under their hash."""
    base = PurePosixPath(PureWindowsPath(name or "").as_posix()).name
    return "".join(c for c in base if c.isprintable())[:200] or "unnamed"
