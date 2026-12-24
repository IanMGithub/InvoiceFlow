"""Defects found by an adversarial review: ways around the approval rules."""

import pytest
from fastapi.testclient import TestClient

from app.extraction.base import RawField, RawInvoice
from app.extraction.rules import RulesProvider
from app.main import create_app
from tests.helpers import Api, find, make_pdf, open_codes

PAPER = {"item_code": "PAPER-A4", "description": "A4 paper cases", "quantity": 10,
         "unit_price": 120, "total": 1200}


def submit(api, number, *lines, total=None, **changes):
    amount = sum(line["total"] for line in lines) if total is None else total
    body = {"vendor_name": "Northstar Office Supply", "invoice_number": number,
            "invoice_date": "2026-03-01", "due_date": "2026-03-31", "po_number": "PO-1001",
            "currency": "USD", "total": amount, "lines": list(lines), **changes}
    return api.send("POST", "/invoices", 201, **body)["invoice"]


def paper(**changes):
    return {**PAPER, **changes}


def as_sent_by_ui(invoice):
    return [
        {"id": line["id"], **{k: line[k] for k in ("item_code", "description", "quantity", "unit_price")},
         "total": None if line["total_cents"] is None else str(line["total_cents"] / 100)}
        for line in invoice["lines"]
    ]


def test_a_missing_unit_price_does_not_skip_the_price_check(api):
    invoice = submit(api, "A", paper(quantity=1, unit_price=None))
    assert find(invoice, "UNIT_PRICE_MISMATCH")["actual"] == "1200"
    assert "UNIT_PRICE_MISMATCH" not in open_codes(submit(api, "B", paper(unit_price=None)))


@pytest.mark.parametrize("printed", ["$150.00/cs", "$125.00*"])
def test_an_unreadable_printed_price_is_reported(api, printed):
    invoice = api.upload(make_pdf(
        lines=[("PAPER-A4", "A4 paper cases", "10", printed, "$1,500.00")],
        subtotal="$1,500.00", tax=None, total="$1,500.00"))
    assert find(invoice, "INVALID_VALUE")["actual"] == printed


def test_negative_line_totals_are_reported(api):
    credit = paper(item_code="TONER-BK", description="Black toner", quantity=1, unit_price=None, total=-300)
    assert "NEGATIVE_AMOUNT" in open_codes(submit(api, "A", paper(), credit))


def test_accepting_an_outdated_problem_is_refused(api):
    over = submit(api, "X", paper(quantity=12, total=1440))
    api.act(submit(api, "Y", paper(quantity=5, total=600)), "approve")
    assert api.accept(over, "QUANTITY_EXCEEDS_PO", expect=409)["code"] == "INVOICE_CHANGED"
    assert find(api.get(f"/invoices/{over['id']}"), "QUANTITY_EXCEEDS_PO")["expected"] == "5"


def test_acceptance_ends_when_the_amount_behind_it_changes(api):
    fee = {"description": "Pallet fee", "quantity": 1, "unit_price": 20, "total": 20}
    invoice = api.accept(submit(api, "A", paper(quantity=1, total=120), fee), "LINE_NOT_ON_PO")
    lines = as_sent_by_ui(invoice)
    lines[1].update(unit_price="1900", total="1900")
    invoice = api.correct(invoice, lines=lines, fields={"total": "2020"})
    assert find(invoice, "LINE_NOT_ON_PO")["status"] == "open"


def test_accepted_duplicate_reopens_when_the_invoices_become_alike(api):
    api.act(submit(api, "D-1", paper(quantity=1, total=120)), "approve")
    second = submit(api, "D-1", paper(quantity=2, total=240), invoice_date="2026-03-02")
    second = api.accept(second, "DUPLICATE_INVOICE")
    lines = as_sent_by_ui(second)
    lines[0].update(quantity="1", total="120")
    second = api.correct(second, lines=lines, fields={"total": "120", "invoice_date": "2026-03-01"})
    assert find(second, "DUPLICATE_INVOICE")["status"] == "open"


def test_vendor_mismatch_does_not_hide_overbilling(api):
    invoice = submit(api, "A", paper(quantity=500, unit_price=900, total=450000),
                     vendor_name="Southstar Office Supply")
    assert {"PO_VENDOR_MISMATCH", "QUANTITY_EXCEEDS_PO", "UNIT_PRICE_MISMATCH",
            "AMOUNT_EXCEEDS_PO"} <= open_codes(invoice)


def test_other_currency_uses_up_quantity_but_is_never_added_to_dollars(api):
    euros = submit(api, "E", paper(unit_price=100, total=1000), currency="EUR")
    for code in ("UNSUPPORTED_CURRENCY", "PO_CURRENCY_MISMATCH"):
        euros = api.accept(euros, code)
    api.act(euros, "approve")
    later = submit(api, "F", paper(quantity=9, total=1080))
    assert {"QUANTITY_EXCEEDS_PO", "PO_BILLING_UNCLEAR"} <= open_codes(later)
    assert api.get("/purchase-orders/1")["billed_cents"] == 0


def test_an_approved_line_without_a_quantity_is_not_counted_as_zero(api):
    vague = api.accept(submit(api, "V", paper(quantity=None, unit_price=None, total=900)), "QUANTITY_NOT_STATED")
    api.act(vague, "approve")
    assert "PO_BILLING_UNCLEAR" in open_codes(submit(api, "W", paper()))


def test_missing_quantity_does_not_hide_overbilling_on_another_line(api):
    invoice = submit(api, "A", paper(quantity=None, unit_price=None), paper(quantity=1000, total=120000))
    assert {"QUANTITY_NOT_STATED", "QUANTITY_EXCEEDS_PO"} <= open_codes(invoice)


def test_editing_one_line_does_not_settle_another(api):
    invoice = submit(api, "A", paper(quantity=1, unit_price="one hundred"),
                     {"item_code": "TONER-BK", "description": "Toner", "quantity": 1, "unit_price": 150, "total": 150})
    lines = as_sent_by_ui(invoice)
    lines[1]["description"] = "Black toner"
    assert find(api.correct(invoice, lines=lines), "INVALID_VALUE")["status"] == "open"


@pytest.mark.parametrize("field", ["vendor_name", "invoice_number"])
def test_punctuation_is_not_a_value(api, field):
    invoice = submit(api, "A", paper(), **{field: "-"})
    assert (find(invoice, "MISSING_FIELD")["field"], find(invoice, "MISSING_FIELD")["waivable"]) == (field, False)


class Inventive(RulesProvider):
    """Returns a line quantity and vendor that are not in the document."""

    def extract(self, document) -> RawInvoice:
        raw = super().extract(document)
        note = "This text was not found in the document."
        raw.lines[0]["quantity"] = RawField("7", "low", note=note)
        raw.fields["vendor_name"] = RawField("Northstar Office Supply", "low", note=note)
        return raw


def test_invented_line_values_and_vendors_need_confirming(settings, pdfs):
    with TestClient(create_app(settings, [Inventive()]), base_url="http://localhost") as client:
        api = Api(client)
        invoice = api.upload(pdfs["valid"])
        flagged = {(e["field"], e["line_position"]) for e in invoice["exceptions"] if e["code"] == "LOW_CONFIDENCE"}
        assert flagged == {("quantity", 1), ("vendor_name", None)}
        lines = as_sent_by_ui(invoice)
        lines[0].update(quantity="10", confirm=True)
        invoice = api.correct(invoice, lines=lines, fields={"vendor_name": "Northstar Office Supply"})
        assert open_codes(invoice) == set()


def test_rejecting_the_first_invoice_clears_the_second(api):
    first = submit(api, "U-2", paper(), po_number=None)
    second = submit(api, "U-2", paper())
    assert open_codes(second) == {"DUPLICATE_INVOICE"}
    api.act(first, "reject", reason="Sent without a PO")
    assert open_codes(api.get(f"/invoices/{second['id']}")) == set()


def test_remembering_a_name_helps_other_waiting_invoices(api):
    first = submit(api, "1", paper(quantity=1, total=120), vendor_name="N. Supplies")
    second = submit(api, "2", paper(quantity=2, total=240), vendor_name="N. Supplies")
    vendor = next(v for v in api.get("/vendors")["vendors"] if v["name"].startswith("North"))
    api.correct(first, vendor_id=vendor["id"], remember_vendor_name=True)
    assert open_codes(api.get(f"/invoices/{second['id']}")) == set()


def test_a_manual_link_survives_a_mistyped_po_number(api):
    invoice = submit(api, "A", {"description": "Copier sheets", "quantity": 1, "unit_price": 120, "total": 120})
    po_line = invoice["purchase_order"]["lines"][0]["id"]
    lines = [{**as_sent_by_ui(invoice)[0], "po_line_id": po_line}]
    invoice = api.correct(invoice, lines=lines)
    invoice = api.correct(invoice, fields={"po_number": "PO-1OO1x"})
    invoice = api.correct(invoice, fields={"po_number": "PO-1001"})
    assert invoice["lines"][0]["match_method"] == "manual"
    assert open_codes(invoice) == set()


def test_extreme_input_gets_a_clear_error(client):
    big = 2**70
    json_header = {"content-type": "application/json"}
    assert client.get(f"/api/v1/invoices/{big}").status_code == 422
    assert client.get("/api/v1/invoices", params={"offset": big}).status_code == 422
    assert client.post("/api/v1/invoices/1/approve", json={"version": big}).status_code == 422
    broken = client.post("/api/v1/invoices", content=b'{"vendor_name": "\\ud800x"}', headers=json_header)
    assert broken.status_code == 422
    assert client.get("/api/v1/invoices").json()["total"] == 0
    huge = client.post("/api/v1/purchase-orders", json={"po_number": "H", "vendor_id": 1, "lines": [
        {"item_code": "A", "description": "A", "quantity": "1000000000000", "unit_price": "1000000"}]})
    assert (huge.status_code, huge.json()["code"]) == (422, "TOTAL_TOO_LARGE")


def test_structured_invoices_can_be_processed_again(api):
    invoice = api.correct(submit(api, "A", paper()), fields={"total": "5"})
    assert api.act(invoice, "reprocess")["total_cents"] == 120000


def test_vendor_names_and_codes_cannot_collide(api):
    api.send("POST", "/vendors", 409, name="New One", aliases=["Northstar Office Supply"])
    api.send("POST", "/vendors", 201, name="By Hand", vendor_code="VENDOR-004")
    assert api.send("POST", "/vendors", 201, name="Automatic")["vendor_code"] == "VENDOR-005"
