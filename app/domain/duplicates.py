"""Find invoices that may already be in the system.

Identical files never get this far: they are caught by their hash on upload.
"""

import re

from app.domain.normalize import format_cents, lookalike_key, reference_key, vendor_key
from app.domain.types import CRITICAL, WARNING, Finding, InvoiceData, OtherInvoice


def find_duplicates(
    invoice: InvoiceData, vendor_id: int | None, others: list[OtherInvoice]
) -> list[Finding]:
    """At most one finding per other invoice, the strongest that applies."""
    findings = []
    key = reference_key(invoice.invoice_number)
    for other in others:
        if not _same_vendor(invoice, vendor_id, other):
            continue
        same_total = invoice.total_cents is not None and invoice.total_cents == other.total_cents
        same_date = invoice.invoice_date is not None and invoice.invoice_date == other.invoice_date
        described = _describe(other)

        if key and key == other.number_key:
            findings.append(Finding(
                "DUPLICATE_INVOICE", "duplicate", CRITICAL,
                f"This vendor's invoice number is already used by {described}.",
                field="invoice_number", actual=invoice.invoice_number,
                related_invoice_id=other.id,
                recommendation="Reject this one, unless they are genuinely different invoices.",
            ))
        elif same_total and same_date:
            findings.append(Finding(
                "POSSIBLE_DUPLICATE", "duplicate", CRITICAL,
                f"Same vendor, date and total as {described}.",
                field="invoice_number", actual=invoice.invoice_number,
                expected=other.number, related_invoice_id=other.id,
                recommendation="Compare the two before approving either.",
            ))
        elif key and other.number_key and _similar(key, other.number_key, same_total):
            findings.append(Finding(
                "SIMILAR_INVOICE", "duplicate", WARNING,
                f"The invoice number is very close to {described}.",
                field="invoice_number", actual=invoice.invoice_number,
                expected=other.number, related_invoice_id=other.id,
                recommendation="Check that this is a separate invoice.",
            ))
    return findings


def _describe(other: OtherInvoice) -> str:
    amount = format_cents(other.total_cents) or "no total"
    return f"invoice {other.number or 'without a number'} ({amount}, {other.status.replace('_', ' ')})"


def _same_vendor(invoice, vendor_id, other: OtherInvoice) -> bool:
    if vendor_id is not None and other.vendor_id is not None:
        return vendor_id == other.vendor_id
    key = vendor_key(invoice.vendor_name)
    return key is not None and key == other.vendor_key


def _similar(a: str, b: str, same_total: bool) -> bool:
    """Lookalike characters or an added suffix, or one typo at the same total.

    Consecutive numbers like 1001 and 1002 also differ by one character, so
    that alone is not suspicious.
    """
    if lookalike_key(a) == lookalike_key(b):
        return True
    short, long = sorted((a, b), key=len)
    if len(short) >= 4 and re.fullmatch(re.escape(short) + r"(?:[a-z]|copy|rev\d?)", long):
        return True
    return same_total and len(short) >= 4 and _one_edit_apart(short, long)


def _one_edit_apart(short: str, long: str) -> bool:
    if len(long) - len(short) > 1:
        return False
    start = 0
    while start < len(short) and short[start] == long[start]:
        start += 1
    if len(short) == len(long):
        rest = start + 1
        swapped = short[start:start + 2] == long[start:start + 2][::-1]
        return short[rest:] == long[rest:] or (swapped and short[start + 2:] == long[start + 2:])
    return short[start:] == long[start + 1:]
