"""Business rules in isolation, without a database or files."""

from datetime import date
from decimal import Decimal

import pytest

from app.domain.duplicates import find_duplicates
from app.domain.normalize import reference_key
from app.domain.reconciliation import reconcile
from app.domain.types import InvoiceData, LineData, OtherInvoice, PoData, PoLineData, RuleSettings
from app.domain.validation import validate
from app.domain.vendors import match_vendor
from app.domain.types import VendorData

RULES = RuleSettings(today=date(2026, 3, 10))


def line(position=1, code="A", quantity="2", price="10", total=2000, **extra):
    return LineData(position, code, extra.pop("description", "Item A"), quantity and Decimal(quantity),
                    price and Decimal(price), total, **extra)


def invoice(**changes) -> InvoiceData:
    values = dict(invoice_number="X-1", vendor_name="Acme", invoice_date=date(2026, 3, 1),
                  due_date=date(2026, 3, 31), po_number="PO-1", subtotal_cents=2000, tax_cents=0,
                  total_cents=2000, currency="USD", lines=[line()])
    return InvoiceData(**{**values, **changes})


def order(**changes) -> PoData:
    values = dict(id=1, po_number="PO-1", vendor_id=1, vendor_name="Acme", currency="USD",
                  total_cents=2000, status="open", lines=[PoLineData(1, "A", "Item A", Decimal(2), Decimal(10))])
    return PoData(**{**values, **changes})


def codes(findings):
    return {finding.code for finding in findings}


def test_clean_invoice():
    assert validate(invoice(), RULES) == []
    assert reconcile(invoice(), 1, order(), RULES).findings == []


@pytest.mark.parametrize("changes,code", [
    ({"due_date": date(2026, 2, 1)}, "DUE_BEFORE_INVOICE_DATE"),
    ({"due_date": None}, "MISSING_DUE_DATE"),
    ({"invoice_date": date(2026, 5, 1), "due_date": date(2026, 6, 1)}, "FUTURE_INVOICE_DATE"),
    ({"currency": "EUR"}, "UNSUPPORTED_CURRENCY"),
    ({"lines": []}, "NO_LINE_ITEMS"),
    ({"lines": [line(quantity="0", total=0)], "subtotal_cents": 0, "total_cents": 0}, "SUSPICIOUS_QUANTITY"),
    ({"lines": [line(quantity="-2", total=-2000)]}, "SUSPICIOUS_QUANTITY"),
    ({"lines": [line(total=None)]}, "INCOMPLETE_LINE"),
    ({"subtotal_cents": 1900, "total_cents": 1900}, "SUBTOTAL_MISMATCH"),
    ({"tax_cents": None, "total_cents": 2160}, "TOTAL_MISMATCH"),
    ({"tax_cents": -5}, "NEGATIVE_AMOUNT"),
])
def test_validation(changes, code):
    assert code in codes(validate(invoice(**changes), RULES))


def test_missing_tax_is_not_a_problem_when_the_total_agrees():
    assert validate(invoice(tax_cents=None), RULES) == []


def test_fractional_quantities_and_fine_prices_are_exact():
    exact = invoice(lines=[line(quantity="1.5", price="33.335", total=5000)],
                    subtotal_cents=5000, total_cents=5000)
    assert validate(exact, RULES) == []


def test_price_tolerance_is_configurable():
    costly = invoice(lines=[line(price="10.10", total=2020)], subtotal_cents=2020, total_cents=2020)
    assert "UNIT_PRICE_MISMATCH" in codes(reconcile(costly, 1, order(), RULES).findings)
    relaxed = RuleSettings(today=RULES.today, price_tolerance_percent=Decimal(1))
    assert "UNIT_PRICE_MISMATCH" not in codes(reconcile(costly, 1, order(), relaxed).findings)


def test_tax_is_not_compared_with_the_order_total():
    assert reconcile(invoice(tax_cents=160, total_cents=2160), 1, order(), RULES).findings == []


@pytest.mark.parametrize("changes,code", [
    ({"status": "closed"}, "PO_NOT_OPEN"),
    ({"vendor_id": 2}, "PO_VENDOR_MISMATCH"),
    ({"currency": "EUR"}, "PO_CURRENCY_MISMATCH"),
    ({"pending_invoice_ids": [9]}, "PO_HAS_PENDING_INVOICES"),
    ({"billed_cents": 1}, None),
    ({"billed_cents": 500}, "AMOUNT_EXCEEDS_PO"),
])
def test_order_state(changes, code):
    assert codes(reconcile(invoice(), 1, order(**changes), RULES).findings) == ({code} if code else set())


def test_unrelated_line_is_not_linked():
    extra = invoice(lines=[line(), line(2, "ZZ", description="Helicopter rental")])
    result = reconcile(extra, 1, order(), RULES)
    assert "LINE_NOT_ON_PO" in codes(result.findings)
    assert [link.line_position for link in result.links] == [1]


def test_equally_similar_order_lines_are_not_chosen_between():
    po = order(lines=[PoLineData(1, "A", "Blue pens large", Decimal(2), Decimal(10)),
                      PoLineData(2, "B", "Blue pens small", Decimal(2), Decimal(10))])
    vague = invoice(lines=[line(code=None, description="Blue pens")])
    assert reconcile(vague, 1, po, RULES).links == []


def test_a_wrong_item_code_is_not_overridden_by_the_description():
    result = reconcile(invoice(lines=[line(code="B")]), 1, order(), RULES)
    assert result.links[0].method == "suggested"


def other(number, total=9999, when=date(2025, 1, 1), vendor_id=1):
    return OtherInvoice(5, vendor_id, "acme", number, reference_key(number), when, total, "approved")


@pytest.mark.parametrize("number,existing,code", [
    ("INV-1001", other("inv 1001"), "DUPLICATE_INVOICE"),
    ("INV-1001", other("INV-1002"), None),  # ordinary consecutive numbers
    ("INV-1001", other("INV-1002", total=2000), "SIMILAR_INVOICE"),
    ("INV-1001", other("INV-I0O1"), "SIMILAR_INVOICE"),
    ("INV-1001A", other("INV-1001"), "SIMILAR_INVOICE"),
    ("INV-9", other("Z", total=2000, when=date(2026, 3, 1)), "POSSIBLE_DUPLICATE"),
    ("INV-1001", other("INV-1001", vendor_id=2), None),  # vendors number independently
    (None, other(None), None),
])
def test_duplicates(number, existing, code):
    found = find_duplicates(invoice(invoice_number=number), 1, [existing])
    assert codes(found) == ({code} if code else set())


def test_vendor_matching_never_guesses():
    vendors = [VendorData(1, "Acme Inc", []), VendorData(2, "Bolt", ["Acme"])]
    assert match_vendor("ACME", vendors).findings[0].code == "VENDOR_AMBIGUOUS"
    assert match_vendor("Acmee", vendors).findings[0].code == "VENDOR_NOT_RECOGNIZED"
    assert match_vendor("bolt ltd.", vendors).vendor_id == 2
