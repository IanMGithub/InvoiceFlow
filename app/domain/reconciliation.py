"""Compare an invoice with its purchase order.

A PO can be billed over several invoices. Quantities and amounts are compared
with what is left on the PO after earlier approved invoices.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from difflib import SequenceMatcher

from app.domain.normalize import clean_text, format_cents, format_number, reference_key
from app.domain.types import (
    CRITICAL, WARNING, Finding, InvoiceData, LineData, PoData, PoLineData, RuleSettings,
)

SUGGESTION_THRESHOLD = 0.6


@dataclass
class LineLink:
    line_position: int
    po_line_id: int
    method: str  # manual, item_code, description or suggested


@dataclass
class Reconciliation:
    links: list[LineLink] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


def _finding(code, severity, message, **details) -> Finding:
    return Finding(code=code, category="purchase_order", severity=severity, message=message, **details)


def missing_po(invoice: InvoiceData) -> Finding:
    if invoice.po_number is None:
        return _finding(
            "NO_PO_NUMBER", CRITICAL, "The invoice does not show a PO number.",
            field="po_number",
            recommendation="Enter the PO number, or accept with a reason if no PO is needed.",
        )
    return _finding(
        "PO_NOT_FOUND", CRITICAL, f"Purchase order {invoice.po_number} was not found.",
        field="po_number", actual=invoice.po_number,
        recommendation="Check the number, or create the purchase order.",
    )


def reconcile(
    invoice: InvoiceData, vendor_id: int | None, po: PoData, settings: RuleSettings
) -> Reconciliation:
    result = Reconciliation()
    if vendor_id is not None and vendor_id != po.vendor_id:
        result.findings.append(_finding(
            "PO_VENDOR_MISMATCH", CRITICAL,
            f"{po.po_number} belongs to a different vendor.",
            field="po_number", expected=po.vendor_name, actual=invoice.vendor_name,
            recommendation="Check the PO number and the vendor.",
        ))
    if po.status != "open":
        result.findings.append(_finding(
            "PO_NOT_OPEN", CRITICAL, f"{po.po_number} is {po.status}.",
            field="po_number", expected="open", actual=po.status,
            recommendation="Find out why it is being billed.",
        ))
    same_currency = invoice.currency is None or invoice.currency == po.currency
    if not same_currency:
        result.findings.append(_finding(
            "PO_CURRENCY_MISMATCH", CRITICAL,
            "The invoice and purchase order use different currencies.",
            field="currency", expected=po.currency, actual=invoice.currency,
            recommendation="Prices were not compared. Check the currency.",
        ))
    if po.uncounted_invoice_ids:
        ids = ", ".join(f"#{i}" for i in po.uncounted_invoice_ids)
        result.findings.append(_finding(
            "PO_BILLING_UNCLEAR", CRITICAL,
            f"What is left on {po.po_number} is not known exactly. Approved invoice {ids} "
            "has a line without a quantity, or uses another currency.",
            field="po_number", actual=ids,
            recommendation="Compare this invoice with that one before accepting.",
        ))
    if po.pending_invoice_ids:
        ids = ", ".join(f"#{i}" for i in po.pending_invoice_ids)
        result.findings.append(_finding(
            "PO_HAS_PENDING_INVOICES", WARNING,
            f"Other invoices for {po.po_number} are waiting for review ({ids}).",
            field="po_number",
            recommendation="Only approved invoices count as billed. Review these together.",
        ))

    links = _link_lines(invoice.lines, po.lines)
    result.links = list(links.values())
    result.findings += _check_lines(invoice, po, links, settings, same_currency)
    if same_currency:
        result.findings += _check_amount(invoice, po, settings)
    return result


def _text_key(value: str | None) -> str:
    return (clean_text(value) or "").casefold()


def _link_lines(lines: list[LineData], po_lines: list[PoLineData]) -> dict[int, LineLink]:
    """Strongest evidence first: a person's choice, the code, the description.

    Similar descriptions are only suggested, and only if one PO line stands out.
    """
    links: dict[int, LineLink] = {}
    ids = {line.id for line in po_lines}

    for line in lines:
        if line.manual_po_line_id in ids:
            links[line.position] = LineLink(line.position, line.manual_po_line_id, "manual")
            continue
        code = reference_key(line.item_code)
        same_code = [p for p in po_lines if code and reference_key(p.item_code) == code]
        if len(same_code) == 1:
            links[line.position] = LineLink(line.position, same_code[0].id, "item_code")
            continue
        text = _text_key(line.description)
        same_text = [p for p in po_lines if text and _text_key(p.description) == text]
        if len(same_text) == 1 and not code:
            links[line.position] = LineLink(line.position, same_text[0].id, "description")

    taken = {link.po_line_id for link in links.values()}
    for line in lines:
        text = _text_key(line.description)
        if line.position in links or not text:
            continue
        scored = sorted(
            (
                (SequenceMatcher(None, text, _text_key(p.description)).ratio()
                 + (0.2 if p.unit_price == line.unit_price else 0), p)
                for p in po_lines if p.id not in taken
            ),
            key=lambda item: item[0], reverse=True,
        )
        clear = scored and (len(scored) == 1 or scored[0][0] - scored[1][0] > 0.1)
        if clear and scored[0][0] >= SUGGESTION_THRESHOLD:
            links[line.position] = LineLink(line.position, scored[0][1].id, "suggested")
            taken.add(scored[0][1].id)
    return links


def _check_lines(
    invoice, po: PoData, links, settings: RuleSettings, compare_prices: bool
) -> list[Finding]:
    findings = []
    po_lines = {line.id: line for line in po.lines}
    invoiced: dict[int, list[LineData]] = {}

    for line in invoice.lines:
        name = line.description or line.item_code or "no description"
        link = links.get(line.position)
        if link is None:
            findings.append(_finding(
                "LINE_NOT_ON_PO", CRITICAL,
                f"Line {line.position} ({name}) is not on {po.po_number}.",
                field="item_code", line=line.position, actual=line.item_code or line.description,
                recommendation="Link it to a PO line if it is the same item. Otherwise query it.",
            ))
            continue
        po_line = po_lines[link.po_line_id]
        invoiced.setdefault(po_line.id, []).append(line)
        if link.method == "suggested":
            findings.append(_finding(
                "LINE_MATCH_UNCONFIRMED", CRITICAL,
                f"Line {line.position} looks like {po_line.item_code}, but this needs confirming.",
                field="item_code", line=line.position,
                expected=f"{po_line.item_code}: {po_line.description}", actual=name,
                recommendation="Confirm the link, or choose another PO line.",
            ))
        if compare_prices:
            findings += _check_price(line, po_line, settings)

    for po_line in po.lines:
        lines = invoiced.get(po_line.id, [])
        remaining = po_line.quantity - po_line.billed_quantity
        if not lines:
            if remaining > 0:
                findings.append(_finding(
                    "PO_LINE_NOT_INVOICED", WARNING,
                    f"{po_line.item_code} is on {po.po_number} but not on this invoice.",
                    field=f"po:{po_line.item_code}", expected=format_number(remaining), actual="0",
                    recommendation="Expected if the order is being billed in parts.",
                ))
            continue
        if any(line.quantity is None for line in lines):
            findings.append(_finding(
                "QUANTITY_NOT_STATED", CRITICAL,
                f"{po_line.item_code} has no quantity, so it cannot be compared with the PO.",
                field="quantity", line=lines[0].position, expected=format_number(remaining),
                recommendation="Enter the quantity from the original document.",
            ))
        # Summed, so splitting an item over two lines cannot hide over-billing.
        quantity = sum((line.quantity or 0 for line in lines), Decimal(0))
        details = {
            "field": "quantity", "line": lines[0].position,
            "expected": format_number(remaining), "actual": format_number(quantity),
        }
        already = (
            f" {format_number(po_line.billed_quantity)} of {format_number(po_line.quantity)}"
            " were already billed." if po_line.billed_quantity else ""
        )
        if quantity > remaining:
            findings.append(_finding(
                "QUANTITY_EXCEEDS_PO", CRITICAL,
                f"{po_line.item_code}: more is billed than is left on {po.po_number}.{already}",
                recommendation="Query the extra quantity, or accept it with a reason.", **details,
            ))
        elif quantity < remaining and all(line.quantity is not None for line in lines):
            findings.append(_finding(
                "QUANTITY_BELOW_PO", WARNING,
                f"{po_line.item_code}: less is billed than is left on {po.po_number}.{already}",
                recommendation="Expected if the order is being billed in parts.", **details,
            ))
    return findings


def _check_price(line: LineData, po_line: PoLineData, settings: RuleSettings) -> list[Finding]:
    price, note = line.unit_price, ""
    allowed = po_line.unit_price * settings.price_tolerance_percent / 100
    if price is None:
        if not line.quantity or line.total_cents is None:
            return []  # reported as a missing quantity or an incomplete line
        price = Decimal(line.total_cents) / 100 / line.quantity
        note = " The invoice shows no unit price, so it was worked out from the line total."
        allowed += Decimal(settings.amount_tolerance_cents) / 100 / abs(line.quantity)
    difference = price - po_line.unit_price
    if abs(difference) <= allowed:
        return []
    higher = difference > 0
    return [_finding(
        "UNIT_PRICE_MISMATCH", CRITICAL if higher else WARNING,
        f"{po_line.item_code}: the unit price is {'higher' if higher else 'lower'} than on the PO.{note}",
        field="unit_price", line=line.position,
        expected=format_number(po_line.unit_price), actual=format_number(round(price, 4)),
        recommendation="Query the price with the vendor, or accept it with a reason."
        if higher else "Check that this is the right item.",
    )]


def _check_amount(invoice, po: PoData, settings: RuleSettings) -> list[Finding]:
    amount = invoice.goods_cents
    if amount is None:
        return []
    remaining = po.total_cents - po.billed_cents
    if amount - remaining <= settings.amount_tolerance_cents:
        return []
    already = f" {format_cents(po.billed_cents)} was already billed." if po.billed_cents else ""
    return [_finding(
        "AMOUNT_EXCEEDS_PO", CRITICAL,
        f"The amount before tax is more than is left on {po.po_number}.{already}",
        field="total_cents", expected=format_cents(remaining), actual=format_cents(amount),
        recommendation="Query the difference, or accept it with a reason.",
    )]
