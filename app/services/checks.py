"""Run every rule on an invoice and keep its exceptions up to date."""

import json
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import utc_now
from app.domain.duplicates import find_duplicates
from app.domain.normalize import reference_key, vendor_key
from app.domain.reconciliation import missing_po, reconcile
from app.domain.types import Finding, InvoiceData, RuleSettings
from app.domain.validation import validate
from app.domain.vendors import match_vendor
from app.models import CheckRun, Invoice, InvoiceException
from app.services import audit, loading


def run_checks(
    session: Session, invoice: Invoice, settings: Settings, actor: str,
    only_if_changed: bool = False,
) -> None:
    """All rules always run, so a reviewer sees every problem at once.

    Background refreshes pass only_if_changed, so that a check with the same
    outcome as before does not fill the history.
    """
    findings, basis = _evaluate(session, invoice, settings)
    results = [finding.to_dict() for finding in findings]
    if only_if_changed:
        previous = session.scalar(
            select(CheckRun.findings).where(CheckRun.invoice_id == invoice.id)
            .order_by(CheckRun.id.desc()).limit(1)
        )
        if previous == results:
            return
        # A reviewer looking at the old findings must not act on them.
        invoice.version = Invoice.version + 1
        session.flush()
        session.refresh(invoice, ["version"])
    session.add(CheckRun(
        invoice_id=invoice.id, invoice_version=invoice.version, findings=results,
    ))
    audit.record(
        session, "invoice.checked", actor, entity_id=invoice.id,
        critical=sum(f.severity == "critical" for f in findings),
        warnings=sum(f.severity == "warning" for f in findings),
    )
    _sync_exceptions(session, invoice, findings, basis, actor)
    session.flush()


def _evaluate(session: Session, invoice: Invoice, settings: Settings):
    """Return the findings, and a function giving the facts behind each one."""
    rules = RuleSettings(
        today=date.today(),
        supported_currencies=settings.supported_currencies,
        amount_tolerance_cents=settings.amount_tolerance_cents,
        price_tolerance_percent=settings.price_tolerance_percent,
    )
    invoice.invoice_number_key = reference_key(invoice.invoice_number)
    invoice.vendor_name_key = vendor_key(invoice.vendor_name)
    data = loading.invoice_data(invoice)
    findings = validate(data, rules)

    if invoice.vendor_match != "manual":
        match = match_vendor(invoice.vendor_name, loading.vendors(session))
        invoice.vendor_id = match.vendor_id
        invoice.vendor_match = "auto" if match.vendor_id else None
        findings += match.findings

    session.flush()
    others = loading.possible_duplicates(session, invoice)
    findings += find_duplicates(data, invoice.vendor_id, others)

    po = loading.find_purchase_order(session, invoice.po_number)
    invoice.purchase_order_id = po.id if po else None
    links = {}
    if po is None:
        findings.append(missing_po(data))
    else:
        po_data = loading.purchase_order_data(session, po, excluding_invoice_id=invoice.id)
        outcome = reconcile(data, invoice.vendor_id, po_data, rules)
        findings += outcome.findings
        links = {link.line_position: link for link in outcome.links}
    for line in invoice.lines:
        link = links.get(line.position)
        if link is None and line.match_method == "manual":
            continue  # keep the choice while the PO number is being corrected
        line.purchase_order_line_id = link.po_line_id if link else None
        line.match_method = link.method if link else None

    context = (data, invoice.vendor_id, invoice.purchase_order_id, {o.id: o for o in others})
    return findings, lambda finding: _basis(finding, *context)


def _basis(finding: Finding, data: InvoiceData, vendor_id, po_id, others) -> str:
    """The facts a person relied on when accepting this finding."""

    def line_facts(line):
        return [line.item_code, line.description, line.quantity, line.unit_price, line.total_cents]

    if finding.category == "purchase_order":
        facts = [vendor_id, po_id, data.currency, data.goods_cents,
                 [line_facts(line) for line in data.lines]]
    elif finding.category == "duplicate":
        other = others[finding.related_invoice_id]
        facts = [vendor_id, data.invoice_date, data.total_cents, other.invoice_date, other.total_cents]
    elif finding.line is not None:
        facts = line_facts(data.lines[finding.line - 1])
    elif finding.category == "extraction":
        facts = [getattr(data, finding.field or "", None)]
    else:
        facts = [data.total_cents, data.invoice_date, data.due_date]
    return json.dumps(facts, default=str)


def _sync_exceptions(session, invoice, findings: list[Finding], basis, actor: str) -> None:
    existing = {
        e.fingerprint: e
        for e in session.scalars(
            select(InvoiceException).where(InvoiceException.invoice_id == invoice.id)
        )
    }
    seen = set()
    for finding in findings:
        if finding.fingerprint in seen:
            continue
        seen.add(finding.fingerprint)
        current = existing.get(finding.fingerprint)
        values = {
            "code": finding.code, "category": finding.category,
            "severity": finding.severity, "waivable": finding.waivable,
            "field": finding.field, "line_position": finding.line,
            "message": finding.message, "expected": finding.expected,
            "actual": finding.actual, "recommendation": finding.recommendation,
            "related_invoice_id": finding.related_invoice_id,
            "basis": basis(finding),
        }
        if current is None:
            current = InvoiceException(
                invoice_id=invoice.id, fingerprint=finding.fingerprint,
                status="open", **values,
            )
            session.add(current)
            session.flush()
            _record(session, "exception.created", audit.SYSTEM, current)
            continue
        # Accepting a 5.00 difference must not also accept a 5,000.00 one.
        changed = any(
            getattr(current, name) != values[name]
            for name in ("expected", "actual", "severity", "basis")
        )
        for name, value in values.items():
            setattr(current, name, value)
        if current.status == "fixed" or (current.status == "accepted" and changed):
            _record(session, "exception.reopened", audit.SYSTEM, current, was=current.status)
            current.status = "open"
            current.resolution_note = current.resolved_by = current.resolved_at = None

    for fingerprint, current in existing.items():
        if fingerprint not in seen and current.status != "fixed":
            _record(session, "exception.fixed", actor, current)
            current.status = "fixed"
            current.resolved_by = actor
            current.resolved_at = utc_now()


def _record(session, event_type, actor, exception, **details) -> None:
    audit.record(
        session, event_type, actor, entity_type="exception", entity_id=exception.id,
        invoice_id=exception.invoice_id, code=exception.code, field=exception.field,
        line=exception.line_position, message=exception.message, **details,
    )
