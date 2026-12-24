from typing import Annotated, Literal

from fastapi import APIRouter, File, Query, Request, Response, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.api import schemas, views
from app.api.deps import ActorDep, SessionDep, SettingsDep
from app.errors import Conflict, NotFound, TooLarge
from app.extraction.document import DocumentError, page_sizes, render_page
from app.models import Invoice, InvoiceException
from app.services import ingestion, processing, review

router = APIRouter(prefix="/invoices", tags=["invoices"])
MONEY = {"subtotal", "tax", "other_charges", "total"}
Status = Literal[
    "uploaded", "processing", "needs_review", "approved", "rejected", "processing_failed"
]


@router.post("/upload", status_code=201)
def upload(
    request: Request, response: Response, session: SessionDep,
    settings: SettingsDep, actor: ActorDep, file: Annotated[UploadFile, File()],
):
    """Upload a PDF. The same file again returns the invoice it already has."""
    data = file.file.read(settings.max_pdf_bytes + 1)
    if len(data) > settings.max_pdf_bytes:
        raise TooLarge(
            "FILE_TOO_LARGE",
            f"The file is larger than {settings.max_pdf_bytes // (1024 * 1024)} MB.",
        )
    state = request.app.state
    invoice, created = ingestion.ingest_pdf(
        session, settings, state.storage, state.providers,
        file_name=file.filename or "", data=data, actor=actor,
    )
    if not created:
        response.status_code = 200
    return {"already_received": not created, "invoice": views.invoice_detail(session, invoice)}


@router.post("", status_code=201)
def submit(
    body: schemas.StructuredInvoiceIn, request: Request, response: Response,
    session: SessionDep, settings: SettingsDep, actor: ActorDep,
):
    """Submit invoice data that is already structured."""
    payload = body.model_dump(exclude_none=True)
    invoice, created = ingestion.ingest_structured(
        session, settings, request.app.state.storage, payload=payload, name=str(body.invoice_number or "structured invoice"),
        actor=actor, source_type="api",
    )
    if not created:
        response.status_code = 200
    return {"already_received": not created, "invoice": views.invoice_detail(session, invoice)}


@router.get("")
def list_invoices(
    session: SessionDep, status: Status | None = None,
    search: Annotated[str | None, Query(max_length=100)] = None,
    with_exceptions: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: schemas.Offset = 0,
):
    query = select(Invoice)
    if status:
        query = query.where(Invoice.status == status)
    if search and search.strip():
        term = search.strip()
        query = query.where(or_(*(
            column.icontains(term, autoescape=True)
            for column in (Invoice.vendor_name, Invoice.invoice_number, Invoice.po_number)
        )))
    if with_exceptions:
        query = query.where(
            select(InvoiceException.id)
            .where(InvoiceException.invoice_id == Invoice.id, InvoiceException.status == "open")
            .exists()
        )
    total = session.scalar(select(func.count()).select_from(query.subquery()))
    rows = session.scalars(
        query.options(
            selectinload(Invoice.exceptions), selectinload(Invoice.vendor),
            selectinload(Invoice.document),
        ).order_by(Invoice.id.desc()).limit(limit).offset(offset)
    )
    return {"total": total, "invoices": [views.invoice_row(row) for row in rows]}


@router.get("/{invoice_id}")
def get(invoice_id: schemas.Id, session: SessionDep):
    return views.invoice_detail(session, review.get_invoice(session, invoice_id))


def _pdf(request: Request, session, invoice_id: int) -> tuple[Invoice, bytes]:
    invoice = review.get_invoice(session, invoice_id)
    if invoice.document.media_type != "application/pdf":
        raise NotFound("NO_PDF", "This invoice was not received as a PDF.")
    try:
        return invoice, request.app.state.storage.read(invoice.document.storage_key)
    except FileNotFoundError as exc:
        raise NotFound("FILE_MISSING", "The original file is no longer on disk.") from exc


@router.get("/{invoice_id}/document")
def document(invoice_id: schemas.Id, request: Request, session: SessionDep):
    invoice, data = _pdf(request, session, invoice_id)
    return Response(data, media_type="application/pdf", headers={
        "content-disposition": f'inline; filename="invoice-{invoice.id}.pdf"',
    })


@router.get("/{invoice_id}/pages")
def pages(invoice_id: schemas.Id, request: Request, session: SessionDep):
    _invoice, data = _pdf(request, session, invoice_id)
    try:
        return {"pages": page_sizes(data)}
    except DocumentError as exc:
        raise Conflict(exc.code, exc.message) from exc


@router.get("/{invoice_id}/pages/{number}.png")
def page_image(invoice_id: schemas.Id, number: int, request: Request, session: SessionDep):
    _invoice, data = _pdf(request, session, invoice_id)
    try:
        return Response(render_page(data, number), media_type="image/png")
    except DocumentError as exc:
        error = NotFound if exc.code == "PAGE_NOT_FOUND" else Conflict
        raise error(exc.code, exc.message) from exc


@router.patch("/{invoice_id}")
def correct(
    invoice_id: schemas.Id, body: schemas.CorrectionIn, session: SessionDep,
    settings: SettingsDep, actor: ActorDep,
):
    """Correct or confirm values. Every check runs again afterwards."""
    values = {
        f"{name}_cents" if name in MONEY else name: getattr(body.fields, name)
        for name in body.fields.model_fields_set
    }
    lines = None
    if body.lines is not None:
        lines = [
            review.LineChange(
                id=line.id, po_line_id=line.po_line_id, confirmed=line.confirm,
                values={
                    "item_code": line.item_code, "description": line.description,
                    "quantity": line.quantity, "unit_price": line.unit_price,
                    "total_cents": line.total,
                },
            )
            for line in body.lines
        ]
    changes = review.Changes(
        fields=values, lines=lines, vendor_id=body.vendor_id,
        remember_vendor_name=body.remember_vendor_name,
    )
    invoice = review.correct(session, settings, invoice_id, body.version, changes, actor)
    return views.invoice_detail(session, invoice)


@router.post("/{invoice_id}/reprocess")
def reprocess(
    invoice_id: schemas.Id, body: schemas.Versioned, request: Request, session: SessionDep,
    settings: SettingsDep, actor: ActorDep,
):
    """Read the document again. Replaces any corrections made so far."""
    state = request.app.state
    review.claim(session, invoice_id, body.version, ("needs_review", "processing_failed"))
    invoice = processing.process_document(
        session, invoice_id, settings, state.storage, state.providers, actor
    )
    return views.invoice_detail(session, invoice)


@router.post("/{invoice_id}/approve")
def approve(
    invoice_id: schemas.Id, body: schemas.ApprovalIn, session: SessionDep,
    settings: SettingsDep, actor: ActorDep,
):
    invoice = review.approve(session, settings, invoice_id, body.version, actor, body.note)
    return views.invoice_detail(session, invoice)


@router.post("/{invoice_id}/reject")
def reject(
    invoice_id: schemas.Id, body: schemas.ReasonIn, session: SessionDep,
    settings: SettingsDep, actor: ActorDep,
):
    invoice = review.reject(session, settings, invoice_id, body.version, actor, body.reason)
    return views.invoice_detail(session, invoice)


@router.post("/{invoice_id}/reopen")
def reopen(
    invoice_id: schemas.Id, body: schemas.ReasonIn, session: SessionDep,
    settings: SettingsDep, actor: ActorDep,
):
    invoice = review.reopen(session, settings, invoice_id, body.version, actor, body.reason)
    return views.invoice_detail(session, invoice)


@router.post("/{invoice_id}/notes", status_code=201)
def add_note(invoice_id: schemas.Id, body: schemas.NoteIn, session: SessionDep, actor: ActorDep):
    review.add_note(session, invoice_id, body.note, actor)
    return {"ok": True}


exceptions_router = APIRouter(prefix="/exceptions", tags=["exceptions"])


@exceptions_router.post("/{exception_id}/accept")
def accept(
    exception_id: schemas.Id, body: schemas.ReasonIn, session: SessionDep, actor: ActorDep
):
    """Accept a problem as it is, with a reason. Fixing one uses PATCH instead."""
    invoice = review.accept_exception(session, exception_id, body.version, body.reason, actor)
    return views.invoice_detail(session, invoice)
