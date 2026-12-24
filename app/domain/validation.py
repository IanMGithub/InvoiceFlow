"""Checks that need only the invoice itself.

Each rule is a function returning findings. To add a rule, write one and list
it in RULES.
"""

from collections.abc import Iterator
from datetime import timedelta

from app.domain.normalize import (
    format_cents, format_number, reference_key, to_cents, vendor_key,
)
from app.domain.types import CRITICAL, WARNING, Finding, InvoiceData, RuleSettings

LABELS = {
    "vendor_name": "vendor name",
    "invoice_number": "invoice number",
    "invoice_date": "invoice date",
    "due_date": "due date",
    "po_number": "PO number",
    "subtotal_cents": "subtotal",
    "tax_cents": "tax",
    "other_charges_cents": "other charges",
    "total_cents": "total",
    "currency": "currency",
    "quantity": "quantity",
    "unit_price": "unit price",
    "item_code": "item code",
    "description": "description",
}
REQUIRED = ("vendor_name", "invoice_number", "invoice_date", "currency", "total_cents")
CONFIRMABLE = (
    "vendor_name", "invoice_number", "invoice_date", "due_date", "po_number", "subtotal_cents",
    "tax_cents", "other_charges_cents", "total_cents", "currency",
)
LINE_VALUES = ("item_code", "description", "quantity", "unit_price", "total_cents")


KEYS = {"vendor_name": vendor_key, "invoice_number": reference_key}


def _finding(code, severity, message, **details) -> Finding:
    details.setdefault("category", "validation")
    return Finding(code=code, severity=severity, message=message, **details)


def required_fields(invoice: InvoiceData, settings) -> Iterator[Finding]:
    for name in REQUIRED:
        value = getattr(invoice, name)
        if name in KEYS:  # "-" is no more a name or number than a blank is
            value = KEYS[name](value)
        if value is None and not _unreadable(invoice.meta, name):
            yield _finding(
                "MISSING_FIELD", CRITICAL, f"The {LABELS[name]} is missing.",
                field=name, waivable=False,
                recommendation="Enter it from the original document. If it is not there, "
                "reject the invoice and ask the vendor for a corrected one.",
            )
    if invoice.due_date is None and not _unreadable(invoice.meta, "due_date"):
        yield _finding(
            "MISSING_DUE_DATE", WARNING, "No due date is shown.", field="due_date",
            recommendation="Add one if the payment terms make it clear.",
        )


def unreadable_values(invoice: InvoiceData, settings) -> Iterator[Finding]:
    places = [(None, invoice.meta, invoice)]
    places += [(line.position, line.meta, line) for line in invoice.lines]
    for position, meta, owner in places:
        for name in meta:
            if name in LABELS and _unreadable(meta, name) and getattr(owner, name) is None:
                yield _finding(
                    "INVALID_VALUE", CRITICAL,
                    f"The {LABELS[name]} could not be understood.",
                    field=name, line=position, actual=meta[name]["raw"],
                    waivable=name not in REQUIRED,
                    recommendation="Check the original document and enter the right value.",
                )


def _unreadable(meta: dict, name: str) -> bool:
    return (meta.get(name) or {}).get("problem") == "unreadable"


def uncertain_values(invoice: InvoiceData, settings) -> Iterator[Finding]:
    for name in CONFIRMABLE:
        details = invoice.meta.get(name) or {}
        value = getattr(invoice, name)
        if value is None:
            continue
        if details.get("problem") == "ambiguous":
            yield _finding(
                "AMBIGUOUS_DATE", CRITICAL,
                f"The {LABELS[name]} could be read in two ways.",
                category="extraction", field=name,
                expected=value.isoformat(), actual=details["raw"],
                recommendation="Confirm the date shown, or correct it.",
            )
        elif details.get("confidence") == "low":
            yield _finding(
                "LOW_CONFIDENCE", CRITICAL,
                f"The {LABELS[name]} needs confirming. {details.get('note') or ''}".strip(),
                category="extraction", field=name, actual=details["raw"],
                recommendation="Compare it with the original document, then confirm or correct it.",
            )


def uncertain_lines(invoice: InvoiceData, settings) -> Iterator[Finding]:
    for line in invoice.lines:
        for name in LINE_VALUES:
            details = line.meta.get(name) or {}
            if details.get("confidence") == "low" and getattr(line, name) is not None:
                yield _finding(
                    "LOW_CONFIDENCE", CRITICAL,
                    f"Line {line.position}: the {LABELS[name] if name != 'total_cents' else 'line total'}"
                    f" needs confirming. {details.get('note') or ''}".strip(),
                    category="extraction", field=name, line=line.position, actual=details["raw"],
                    recommendation="Compare the line with the original document, then confirm or correct it.",
                )


def extraction_quality(invoice: InvoiceData, settings) -> Iterator[Finding]:
    notes = invoice.meta.get("_extraction") or {}
    if notes.get("no_text"):
        yield _finding(
            "NO_READABLE_TEXT", WARNING,
            "This PDF has no readable text. It is probably a scan.",
            category="extraction",
            recommendation="Enter the details by hand from the page image.",
        )
    if notes.get("fallback"):
        yield _finding(
            "EXTRACTION_FALLBACK", WARNING,
            f"{notes['fallback']} The built-in reader was used instead.",
            category="extraction",
            recommendation="Check the values with extra care, or process the file again later.",
        )


def date_order(invoice: InvoiceData, settings: RuleSettings) -> Iterator[Finding]:
    issued, due = invoice.invoice_date, invoice.due_date
    if issued and due and due < issued:
        yield _finding(
            "DUE_BEFORE_INVOICE_DATE", CRITICAL,
            "The due date is earlier than the invoice date.",
            field="due_date", expected=f"{issued.isoformat()} or later",
            actual=due.isoformat(),
            recommendation="Check both dates against the original document.",
        )
    if issued and issued > settings.today + timedelta(days=1):
        yield _finding(
            "FUTURE_INVOICE_DATE", WARNING, "The invoice date is in the future.",
            field="invoice_date", actual=issued.isoformat(),
            recommendation="Check the date against the original document.",
        )


def currency(invoice: InvoiceData, settings: RuleSettings) -> Iterator[Finding]:
    if invoice.currency and invoice.currency not in settings.supported_currencies:
        yield _finding(
            "UNSUPPORTED_CURRENCY", CRITICAL,
            f"{invoice.currency} is not a supported currency. Amounts are not converted.",
            field="currency", expected=", ".join(settings.supported_currencies),
            actual=invoice.currency,
            recommendation="Handle this invoice outside InvoiceFlow, or accept it with a reason.",
        )


def amounts(invoice: InvoiceData, settings) -> Iterator[Finding]:
    if invoice.total_cents is not None and invoice.total_cents < 0:
        yield _finding(
            "NEGATIVE_AMOUNT", CRITICAL,
            "The total is negative. Credit notes are not supported.",
            field="total_cents", actual=format_cents(invoice.total_cents), waivable=False,
            recommendation="Reject it here and process the credit separately.",
        )
    elif invoice.total_cents == 0:
        yield _finding(
            "ZERO_TOTAL", CRITICAL, "The total is zero.",
            field="total_cents", actual="0.00",
            recommendation="Check that the total was read correctly.",
        )
    for name in ("subtotal_cents", "tax_cents"):
        value = getattr(invoice, name)
        if value is not None and value < 0:
            yield _finding(
                "NEGATIVE_AMOUNT", CRITICAL, f"The {LABELS[name]} is negative.",
                field=name, actual=format_cents(value),
                recommendation="Check the amount against the original document.",
            )


def lines(invoice: InvoiceData, settings: RuleSettings) -> Iterator[Finding]:
    if not invoice.lines:
        yield _finding(
            "NO_LINE_ITEMS", CRITICAL, "No line items were found.", field="lines",
            recommendation="Add the lines from the original document.",
        )
    for line in invoice.lines:
        where = {"line": line.position}
        if line.quantity is not None and line.quantity <= 0:
            yield _finding(
                "SUSPICIOUS_QUANTITY", CRITICAL,
                f"Line {line.position} has a quantity of zero or less.",
                field="quantity", actual=format_number(line.quantity), **where,
                recommendation="Check the quantity against the original document.",
            )
        if line.unit_price is not None and line.unit_price < 0:
            yield _finding(
                "NEGATIVE_AMOUNT", CRITICAL,
                f"Line {line.position} has a negative unit price.",
                field="unit_price", actual=format_number(line.unit_price), **where,
                recommendation="Check whether this line is a discount or an error.",
            )
        if line.total_cents is not None and line.total_cents < 0:
            yield _finding(
                "NEGATIVE_AMOUNT", CRITICAL, f"Line {line.position} has a negative total.",
                field="total_cents", actual=format_cents(line.total_cents), **where,
                recommendation="Check whether this line is a discount or an error.",
            )
        if line.total_cents is None:
            yield _finding(
                "INCOMPLETE_LINE", CRITICAL, f"Line {line.position} has no total.",
                field="total_cents", **where,
                recommendation="Enter the line total from the original document.",
            )
        elif line.quantity is not None and line.unit_price is not None:
            expected = to_cents(line.quantity * line.unit_price)
            if abs(expected - line.total_cents) > settings.amount_tolerance_cents:
                yield _finding(
                    "LINE_TOTAL_MISMATCH", CRITICAL,
                    f"Line {line.position}: quantity times unit price does not equal the line total.",
                    field="total_cents", expected=format_cents(expected),
                    actual=format_cents(line.total_cents), **where,
                    recommendation="Correct the line if it was misread. Otherwise query it with the vendor.",
                )


def totals(invoice: InvoiceData, settings: RuleSettings) -> Iterator[Finding]:
    tolerance = settings.amount_tolerance_cents
    line_totals = [line.total_cents for line in invoice.lines]
    line_sum = sum(line_totals) if line_totals and None not in line_totals else None
    subtotal = invoice.subtotal_cents

    if subtotal is not None and line_sum is not None and abs(subtotal - line_sum) > tolerance:
        yield _finding(
            "SUBTOTAL_MISMATCH", CRITICAL,
            "The line totals do not add up to the subtotal.",
            field="subtotal_cents", expected=format_cents(line_sum),
            actual=format_cents(subtotal),
            recommendation="Look for a missing or misread line. Otherwise query it with the vendor.",
        )

    base = subtotal if subtotal is not None else line_sum
    if base is None or invoice.total_cents is None:
        return
    expected = base + (invoice.tax_cents or 0) + (invoice.other_charges_cents or 0)
    if abs(expected - invoice.total_cents) > tolerance:
        base_name = "subtotal" if subtotal is not None else "sum of the lines"
        message = f"The {base_name} plus tax and other charges does not equal the total."
        if invoice.tax_cents is None:
            message += " No tax amount was found."
        yield _finding(
            "TOTAL_MISMATCH", CRITICAL, message, field="total_cents",
            expected=format_cents(expected), actual=format_cents(invoice.total_cents),
            recommendation="Check for tax, shipping or a discount that was not read.",
        )


RULES = (
    extraction_quality, required_fields, unreadable_values, uncertain_values,
    uncertain_lines, date_order,
    currency, amounts, lines, totals,
)


def validate(invoice: InvoiceData, settings: RuleSettings) -> list[Finding]:
    return [finding for rule in RULES for finding in rule(invoice, settings)]
