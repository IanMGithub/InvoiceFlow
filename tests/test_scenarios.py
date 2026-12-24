"""The 22 required scenarios, from file upload to decision, through the API."""

import pytest
from fastapi.testclient import TestClient

from app.extraction.base import ExtractionError
from app.extraction.rules import RulesProvider
from app.main import create_app
from tests.helpers import Api, find, make_pdf, open_codes


def test_01_valid_invoice_has_no_critical_problems(api, pdfs):
    invoice = api.upload(pdfs["valid"])
    assert invoice["status"] == "needs_review"  # never approved automatically
    assert invoice["ready_to_approve"] is True
    assert invoice["exceptions"] == []
    assert invoice["vendor"] == "Northstar Office Supply"
    assert invoice["invoice_number"] == "INV-2001"
    assert invoice["invoice_date"] == "2026-03-03"
    assert invoice["due_date"] == "2026-04-02"
    assert (invoice["subtotal_cents"], invoice["tax_cents"], invoice["total_cents"]) == (
        210000, 16800, 226800)
    assert invoice["currency"] == "USD"
    assert invoice["payment_terms"] == "Net 30"
    assert [(line["item_code"], line["quantity"], line["unit_price"], line["total_cents"],
             line["match_method"]) for line in invoice["lines"]] == [
        ("PAPER-A4", "10", "120", 120000, "item_code"),
        ("TONER-BK", "6", "150", 90000, "item_code"),
    ]


def test_02_missing_invoice_number(api, pdfs):
    invoice = api.upload(pdfs["missing_invoice_number"])
    assert invoice["invoice_number"] is None
    problem = find(invoice, "MISSING_FIELD")
    assert (problem["field"], problem["waivable"]) == ("invoice_number", False)


def test_03_missing_vendor(api, pdfs):
    invoice = api.upload(pdfs["missing_vendor"])
    assert invoice["vendor_id"] is None
    assert not invoice["ready_to_approve"]
    assert any(e["field"] == "vendor_name" for e in invoice["exceptions"])


def test_04_invalid_date_is_reported_with_the_original_text(api, pdfs):
    invoice = api.upload(pdfs["invalid_date"])
    assert invoice["invoice_date"] is None
    problem = find(invoice, "INVALID_VALUE")
    assert (problem["field"], problem["actual"]) == ("invoice_date", "February 31, 2026")


@pytest.mark.parametrize("total,code", [("$0.00", "ZERO_TOTAL"), ("-$50.00", "NEGATIVE_AMOUNT")])
def test_05_invalid_total(api, total, code):
    assert code in open_codes(api.upload(make_pdf(total=total)))


def test_06_subtotal_plus_tax_does_not_equal_total(api, pdfs):
    problem = find(api.upload(pdfs["total_mismatch"]), "TOTAL_MISMATCH")
    assert (problem["expected"], problem["actual"]) == ("2,268.00", "2,628.00")


def test_07_line_total_mismatch(api, pdfs):
    problem = find(api.upload(pdfs["line_total_mismatch"]), "LINE_TOTAL_MISMATCH")
    assert (problem["line_position"], problem["expected"], problem["actual"]) == (
        1, "1,200.00", "1,250.00")


def test_08_duplicate_invoice_number_and_identical_file(api, pdfs):
    first = api.upload(pdfs["valid"])
    again = api.upload(pdfs["valid"], name="renamed.pdf", expect=200)
    assert again["id"] == first["id"]
    second = api.upload(pdfs["same_number_different_file"])
    assert second["id"] != first["id"]
    assert find(second, "DUPLICATE_INVOICE")["related_invoice_id"] == first["id"]
    # Only the later copy is suspicious.
    assert api.get(f"/invoices/{first['id']}")["exceptions"] == []


def test_09_potential_duplicate(api, pdfs):
    first = api.upload(pdfs["valid"])
    second = api.upload(pdfs["same_amount_new_number"])
    assert find(second, "POSSIBLE_DUPLICATE")["related_invoice_id"] == first["id"]
    assert "DUPLICATE_INVOICE" not in open_codes(second)


def test_10_missing_purchase_order(api, pdfs):
    assert open_codes(api.upload(pdfs["unknown_po"])) == {"PO_NOT_FOUND"}
    assert "NO_PO_NUMBER" in open_codes(api.upload(pdfs["no_po"]))


def test_11_vendor_mismatch(api, pdfs):
    problem = find(api.upload(pdfs["po_of_other_vendor"]), "PO_VENDOR_MISMATCH")
    assert (problem["expected"], problem["actual"]) == (
        "Northstar Office Supply", "Southstar Office Supply")


def test_12_quantity_mismatch(api, pdfs):
    problem = find(api.upload(pdfs["quantity_over_po"]), "QUANTITY_EXCEEDS_PO")
    assert (problem["expected"], problem["actual"]) == ("10", "12")
    partial = api.upload(pdfs["partial_delivery"])
    assert open_codes(partial) == set()  # billing part of an order is allowed
    assert {"QUANTITY_BELOW_PO", "PO_LINE_NOT_INVOICED"} <= open_codes(partial, "warning")


def test_13_unit_price_mismatch(api, pdfs):
    problem = find(api.upload(pdfs["price_over_po"]), "UNIT_PRICE_MISMATCH")
    assert (problem["severity"], problem["expected"], problem["actual"]) == (
        "critical", "120", "125")


def test_14_amount_exceeds_purchase_order(api, pdfs):
    problem = find(api.upload(pdfs["quantity_over_po"]), "AMOUNT_EXCEEDS_PO")
    assert (problem["expected"], problem["actual"]) == ("2,100.00", "2,340.00")


def test_15_uncertain_or_incomplete_extraction(api, pdfs):
    assert find(api.upload(pdfs["ambiguous_date"]), "AMBIGUOUS_DATE")["actual"] == "03/04/2026"
    scan = api.upload(pdfs["scanned"])
    assert scan["status"] == "needs_review"  # can be typed in by hand
    assert "NO_READABLE_TEXT" in open_codes(scan, "warning")
    assert scan["total_cents"] is None


def test_16_corrupted_pdf_fails_clearly_and_keeps_its_record(api, pdfs):
    invoice = api.upload(pdfs["corrupted"])
    assert (invoice["status"], invoice["failure_code"]) == ("processing_failed", "PDF_UNREADABLE")
    api.act(invoice, "approve", expect=409)
    assert api.act(invoice, "reject", reason="Damaged file")["status"] == "rejected"


def test_17_unsupported_file(api):
    error = api.upload(b"just some text", name="invoice.pdf", expect=415)
    assert error["code"] == "NOT_A_PDF"
    assert api.get("/invoices")["total"] == 0


class Broken:
    name = "broken"

    def extract(self, document):
        raise ExtractionError("PROVIDER_UNAVAILABLE", "The service did not answer.")


class Crashing:
    name = "crashing"

    def extract(self, document):
        raise RuntimeError("secret invoice text")


def test_18_provider_unavailable_falls_back_and_failures_can_be_retried(settings, pdfs):
    with TestClient(create_app(settings, [Broken(), RulesProvider()]),
                    base_url="http://localhost") as client:
        invoice = Api(client).upload(pdfs["valid"])
        assert invoice["invoice_number"] == "INV-2001"
        assert "EXTRACTION_FALLBACK" in open_codes(invoice, "warning")
        assert [run["status"] for run in invoice["extraction_runs"]] == ["failed", "completed"]

    with TestClient(create_app(settings, [Crashing()]), base_url="http://localhost") as client:
        failed = Api(client).upload(pdfs["no_po"])
        assert (failed["status"], failed["failure_code"]) == ("processing_failed", "INTERNAL_ERROR")
        assert "secret" not in str(failed)

    # The prototype refused this forever as a duplicate.
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        retried = Api(client).act(failed, "reprocess")
        assert (retried["status"], retried["invoice_number"]) == ("needs_review", "INV-2011")


def test_19_manual_correction_reruns_checks_and_is_recorded(api, pdfs):
    invoice = api.upload(pdfs["missing_invoice_number"])
    fixed = api.correct(invoice, actor="Dana", fields={"invoice_number": "INV-7"})
    assert open_codes(fixed) == set()
    assert (find(fixed, "MISSING_FIELD")["status"], find(fixed, "MISSING_FIELD")["resolved_by"]) == (
        "fixed", "Dana")
    event = next(e for e in api.get("/audit-events", invoice_id=invoice["id"])["events"]
                 if e["event_type"] == "field.corrected")
    assert event["actor"] == "Dana"
    assert event["details"] == {"field": "invoice_number", "before": None, "after": "INV-7"}


def test_20_successful_approval_is_explicit_and_recorded(api, pdfs):
    approved = api.act(api.upload(pdfs["valid"]), "approve", actor="Dana", note="Goods received")
    assert approved["status"] == "approved"
    decision = approved["decisions"][0]
    assert (decision["action"], decision["actor"], decision["reason"]) == (
        "approved", "Dana", "Goods received")
    api.correct(approved, fields={"total": "1.00"}, expect=409)
    api.act(approved, "reject", reason="Too late", expect=409)


def test_21_rejection_needs_a_reason_and_can_be_reopened(api, pdfs):
    invoice = api.upload(pdfs["valid"])
    api.act(invoice, "reject", expect=422)
    api.act(invoice, "reject", reason="  ", expect=422)
    rejected = api.act(invoice, "reject", reason="Not our order")
    assert rejected["status"] == "rejected"
    reopened = api.act(rejected, "reopen", reason="Rejected by mistake")
    assert reopened["status"] == "needs_review"
    assert [d["action"] for d in reopened["decisions"]] == ["rejected", "reopened"]


def test_22_approval_is_refused_while_critical_problems_are_open(api, pdfs):
    invoice = api.upload(pdfs["price_over_po"])
    error = api.act(invoice, "approve", expect=409)
    assert error["code"] == "APPROVAL_BLOCKED"
    assert {e["code"] for e in error["details"]["exceptions"]} == {
        "UNIT_PRICE_MISMATCH", "AMOUNT_EXCEEDS_PO"}
    invoice = api.get(f"/invoices/{invoice['id']}")
    assert invoice["status"] == "needs_review"
    invoice = api.accept(invoice, "UNIT_PRICE_MISMATCH")
    invoice = api.accept(invoice, "AMOUNT_EXCEEDS_PO")
    assert api.act(invoice, "approve")["status"] == "approved"
