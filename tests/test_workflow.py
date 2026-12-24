"""Rules that must hold whatever the user interface does."""

import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.main import create_app
from app.models import Invoice
from tests.helpers import Api, find, make_pdf, open_codes


def test_a_purchase_order_cannot_be_billed_twice(api):
    """The prototype matched the same PO in full any number of times."""
    first = api.upload(make_pdf(number="A-100"))
    second = api.upload(make_pdf(number="B-200", date="March 9, 2026"))
    assert "PO_HAS_PENDING_INVOICES" in open_codes(second, "warning")
    api.act(first, "approve")

    # The second was clean when it was opened. That view is now out of date.
    assert api.act(second, "approve", expect=409)["code"] == "INVOICE_CHANGED"
    second = api.get(f"/invoices/{second['id']}")
    error = api.act(second, "approve", expect=409)
    assert {"QUANTITY_EXCEEDS_PO", "AMOUNT_EXCEEDS_PO"} <= {
        e["code"] for e in error["details"]["exceptions"]}
    assert "10 of 10 were already billed" in find(
        api.get(f"/invoices/{second['id']}"), "QUANTITY_EXCEEDS_PO")["message"]


def test_partial_invoices_use_up_the_order(api):
    def part(number, date, quantity, amount):
        return api.upload(make_pdf(
            number=number, date=date, tax=None, subtotal=amount, total=amount,
            lines=[("PAPER-A4", "A4 paper cases", quantity, "$120.00", amount)],
        ))

    api.act(part("P-1", "March 1, 2026", "4", "$480.00"), "approve")
    second = part("P-2", "March 2, 2026", "6", "$720.00")
    assert open_codes(second) == set()
    api.act(second, "approve")
    third = part("P-3", "March 3, 2026", "1", "$120.00")
    assert find(third, "QUANTITY_EXCEEDS_PO")["expected"] == "0"

    po = api.get(f"/purchase-orders/{second['purchase_order_id']}")
    assert (po["billing_status"], po["billed_cents"]) == ("partly_billed", 120000)


def test_splitting_an_item_over_two_lines_does_not_hide_overbilling(api):
    line = ("PAPER-A4", "A4 paper cases", "6", "$120.00", "$720.00")
    invoice = api.upload(make_pdf(lines=[line, line], subtotal="$1,440.00", tax=None,
                                  total="$1,440.00"))
    assert find(invoice, "QUANTITY_EXCEEDS_PO")["actual"] == "12"


def test_stale_versions_are_refused(api, pdfs):
    invoice = api.upload(pdfs["missing_invoice_number"])
    api.correct(invoice, fields={"invoice_number": "INV-7"})
    for path in ("approve", "reject"):
        error = api.act(invoice, path, expect=409, **({"reason": "stale"} if path == "reject" else {}))
        assert error["code"] == "INVOICE_CHANGED"


def test_only_one_of_two_simultaneous_approvals_succeeds(client, pdfs):
    invoice = Api(client).upload(pdfs["valid"])
    results = []

    def approve():
        results.append(client.post(
            f"/api/v1/invoices/{invoice['id']}/approve", json={"version": invoice["version"]}
        ).status_code)

    threads = [threading.Thread(target=approve) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [200] + [409] * 5
    assert len(Api(client).get(f"/invoices/{invoice['id']}")["decisions"]) == 1


def test_simultaneous_approvals_cannot_overspend_one_order(client):
    api = Api(client)
    invoices = [api.upload(make_pdf(number=f"{c}-1", date=f"March {i}, 2026"))
                for i, c in enumerate("ABCD", start=1)]
    results = []

    def approve(invoice):
        results.append(client.post(
            f"/api/v1/invoices/{invoice['id']}/approve", json={"version": invoice["version"]}
        ).status_code)

    threads = [threading.Thread(target=approve, args=(i,)) for i in invoices]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [200, 409, 409, 409]


def test_the_same_file_uploaded_at_once_makes_one_invoice(client, pdfs):
    codes = []

    def upload():
        codes.append(client.post("/api/v1/invoices/upload", files={
            "file": ("a.pdf", pdfs["valid"], "application/pdf")}).status_code)

    threads = [threading.Thread(target=upload) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(codes) == [200] * 4 + [201]
    assert Api(client).get("/invoices")["total"] == 1


def test_problems_that_must_be_fixed_cannot_be_accepted(api, pdfs):
    invoice = api.upload(pdfs["missing_invoice_number"])
    assert api.accept(invoice, "MISSING_FIELD", expect=409)["code"] == "MUST_BE_FIXED"


def test_acceptance_does_not_cover_a_different_value(api, pdfs):
    invoice = api.accept(api.upload(pdfs["total_mismatch"]), "TOTAL_MISMATCH")
    assert open_codes(invoice) == set()
    # An unrelated correction keeps the acceptance...
    invoice = api.correct(invoice, fields={"payment_terms": "Net 45"})
    assert find(invoice, "TOTAL_MISMATCH")["status"] == "accepted"
    # ...but a new total needs a new decision.
    invoice = api.correct(invoice, fields={"total": "9,000.00"})
    assert find(invoice, "TOTAL_MISMATCH")["status"] == "open"


def test_confirming_an_uncertain_value_clears_it(api, pdfs):
    invoice = api.upload(pdfs["ambiguous_date"])
    assert invoice["invoice_date"] == "2026-03-04"
    invoice = api.correct(invoice, fields={"invoice_date": "2026-03-04"})
    assert open_codes(invoice) == set()
    assert invoice["field_meta"]["invoice_date"]["raw"] == "03/04/2026"  # evidence kept


def test_unknown_vendor_can_be_linked_and_remembered(api, pdfs):
    invoice = api.upload(make_pdf(vendor="Northstar Supplies"))
    assert "VENDOR_NOT_RECOGNIZED" in open_codes(invoice)
    vendor = next(v for v in api.get("/vendors")["vendors"] if v["name"].startswith("Northstar"))
    invoice = api.correct(invoice, vendor_id=vendor["id"], remember_vendor_name=True)
    assert open_codes(invoice) == set()
    second = api.upload(make_pdf(vendor="NORTHSTAR SUPPLIES, INC.", number="N-2"))
    assert second["vendor_id"] == vendor["id"]


def test_adding_a_vendor_or_order_refreshes_waiting_invoices(api, pdfs):
    invoice = api.upload(make_pdf(vendor="Harbor Lane Trading", po="PO-55"))
    assert open_codes(invoice) == {"VENDOR_NOT_RECOGNIZED", "PO_NOT_FOUND"}
    vendor = api.send("POST", "/vendors", 201, name="Harbor Lane Trading")
    api.send("POST", "/purchase-orders", 201, po_number="PO-55", vendor_id=vendor["id"], lines=[
        {"item_code": "PAPER-A4", "description": "A4 paper cases", "quantity": "10", "unit_price": "120"},
        {"item_code": "TONER-BK", "description": "Black toner", "quantity": "6", "unit_price": "150"},
    ])
    assert open_codes(api.get(f"/invoices/{invoice['id']}")) == set()


def test_unrelated_changes_do_not_fill_the_history(api, pdfs):
    invoice = api.upload(pdfs["valid"])
    before = len(api.get("/audit-events", invoice_id=invoice["id"])["events"])
    api.send("POST", "/vendors", 201, name="Somebody Else")
    assert len(api.get("/audit-events", invoice_id=invoice["id"])["events"]) == before


def test_similar_description_is_only_a_suggestion(api):
    invoice = api.upload(make_pdf(lines=[
        ("", "A4 paper case (box)", "10", "$120.00", "$1,200.00"),
        ("", "Black toner", "6", "$150.00", "$900.00"),
    ]))
    assert [line["match_method"] for line in invoice["lines"]] == ["suggested", "description"]
    assert open_codes(invoice) == {"LINE_MATCH_UNCONFIRMED"}
    lines = [
        {"id": line["id"], "description": line["description"], "quantity": line["quantity"],
         "unit_price": line["unit_price"], "total": f"{line['total_cents'] / 100:.2f}",
         "po_line_id": line["purchase_order_line_id"]}
        for line in invoice["lines"]
    ]
    invoice = api.correct(invoice, lines=lines)
    assert open_codes(invoice) == set()
    assert invoice["lines"][0]["match_method"] == "manual"


def test_a_scan_can_be_typed_in_and_approved(api, pdfs):
    invoice = api.upload(pdfs["scanned"])
    invoice = api.correct(invoice, fields={
        "vendor_name": "Northstar Office Supply", "invoice_number": "S-1",
        "invoice_date": "2026-03-01", "po_number": "1001", "total": "480", "currency": "USD",
    }, lines=[{"item_code": "PAPER-A4", "quantity": "4", "unit_price": "120", "total": "480.00"}])
    assert open_codes(invoice) == set()
    assert api.act(invoice, "approve")["status"] == "approved"


def test_history_cannot_be_rewritten(api, settings, pdfs):
    api.act(api.upload(pdfs["valid"]), "approve")
    connection = sqlite3.connect(settings.database_path)
    for table in ("audit_events", "decisions", "check_runs", "extraction_runs"):
        assert connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] > 0
        for statement in (f"DELETE FROM {table}", f"UPDATE {table} SET created_at = 'x'"):
            with pytest.raises(sqlite3.DatabaseError, match="insert-only"):
                connection.execute(statement)
    connection.close()


def test_audit_trail_covers_the_whole_story(api, pdfs):
    invoice = api.upload(pdfs["total_mismatch"])
    invoice = api.accept(invoice, "TOTAL_MISMATCH")
    api.send("POST", f"/invoices/{invoice['id']}/notes", 201, note="Called the vendor")
    api.act(invoice, "approve")
    events = api.get("/audit-events", invoice_id=invoice["id"], limit=200)["events"]
    assert {
        "invoice.received", "extraction.started", "extraction.completed", "invoice.checked",
        "exception.created", "exception.accepted", "invoice.note_added", "invoice.approved",
    } <= {event["event_type"] for event in events}


def test_interrupted_processing_can_be_retried_after_restart(settings, pdfs):
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        invoice = Api(client).upload(pdfs["valid"])
        with Session(client.app.state.engine) as session:
            session.get(Invoice, invoice["id"]).status = "processing"
            session.commit()
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        stuck = Api(client).get(f"/invoices/{invoice['id']}")
        assert stuck["failure_code"] == "INTERRUPTED"
        assert Api(client).act(stuck, "reprocess")["status"] == "needs_review"


def test_structured_submission_and_bad_values(api):
    body = {
        "vendor_name": "Northstar Office Supply", "invoice_number": "API-1",
        "invoice_date": "2026-03-01", "po_number": "po 1001", "total": 2100, "currency": "USD",
        "lines": [
            {"item_code": "paper-a4", "quantity": 10, "unit_price": "120.00", "total": "1200.00"},
            {"item_code": "TONER-BK", "quantity": 6, "unit_price": 150, "total": 900.0},
        ],
    }
    created = api.send("POST", "/invoices", 201, **body)["invoice"]
    assert open_codes(created) == set()
    assert api.send("POST", "/invoices", 200, **body)["already_received"] is True
    bad = api.send("POST", "/invoices", 201, **{**body, "invoice_number": "API-2", "total": "lots"})
    assert find(bad["invoice"], "INVALID_VALUE")["actual"] == "lots"


@pytest.mark.parametrize("content", [
    b'{"total": NaN}', b'{"total": 1e999}', b"{", b"[]", b'{"unknown": 1}', b"\xff\xfe",
])
def test_malformed_json_gets_a_clear_error(client, content):
    response = client.post("/api/v1/invoices", content=content,
                           headers={"content-type": "application/json"})
    assert response.status_code in (400, 422)
    assert response.json()["code"]


def test_correction_input_is_validated(api, pdfs):
    invoice = api.upload(pdfs["valid"])
    error = api.correct(invoice, expect=422, fields={"total": "1,23,4", "invoice_date": "03/04/2026"})
    assert {problem["field"] for problem in error["details"]} == {
        "fields.total", "fields.invoice_date"}
    api.correct(invoice, expect=422, fields={"status": "approved"})
    api.correct(invoice, expect=422, vendor_id=999)
    unchanged = api.get(f"/invoices/{invoice['id']}")
    assert (unchanged["version"], unchanged["total_cents"]) == (invoice["version"], 226800)


def test_empty_optional_values_are_allowed_and_wrong_types_are_not(api, pdfs):
    invoice = api.upload(pdfs["valid"])
    invoice = api.correct(invoice, fields={"payment_terms": None, "due_date": "", "tax": "168.00"})
    assert (invoice["payment_terms"], invoice["due_date"]) == (None, None)
    for bad in ({"payment_terms": ["x"]}, {"payment_terms": "x" * 5001}, {"total": 1.5}, {"total": True}):
        api.correct(invoice, expect=422, fields=bad)
    api.send("POST", "/vendors", 201, name="Null Fields", email=None, address=None, vendor_code=None)
    api.send("POST", "/purchase-orders", 422, po_number="X", vendor_id=1, lines=[
        {"item_code": "A", "description": "B", "quantity": None, "unit_price": "x"}])
    assert api.act(invoice, "approve", note=None)["status"] == "approved"


def test_requests_from_other_sites_and_hosts_are_refused(client, pdfs):
    files = {"file": ("a.pdf", pdfs["valid"], "application/pdf")}
    path = "/api/v1/invoices/upload"
    assert client.post(path, files=files, headers={"origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/v1/invoices", headers={"host": "evil.example"}).status_code == 400
    assert client.post(path, files=files, headers={"origin": "http://localhost"}).status_code == 201


def test_size_limit_and_file_names(settings, pdfs, tmp_path):
    small = Settings(database_path=settings.database_path, upload_dir=settings.upload_dir,
                     max_pdf_bytes=3000)
    with TestClient(create_app(small), base_url="http://localhost") as client:
        assert Api(client).upload(pdfs["valid"], expect=413)["code"] == "FILE_TOO_LARGE"
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        invoice = Api(client).upload(pdfs["valid"], name="../../etc/passwd.pdf")
        assert invoice["document"]["name"] == "passwd.pdf"
    stored = [p for p in settings.upload_dir.rglob("*") if p.is_file()]
    assert len(stored) == 1 and len(stored[0].stem) == 64


def test_document_and_page_images(client, pdfs):
    invoice = Api(client).upload(pdfs["valid"])
    base = f"/api/v1/invoices/{invoice['id']}"
    assert client.get(f"{base}/document").content == pdfs["valid"]
    image = client.get(f"{base}/pages/1.png")
    assert image.headers["content-type"] == "image/png"
    assert client.get(f"{base}/pages/2.png").status_code == 404


def test_reviewer_names(api, pdfs):
    invoice = api.upload(pdfs["valid"])
    assert api.act(invoice, "approve", expect=422, actor="system")["code"] == "INVALID_ACTOR"
    assert api.act(invoice, "approve", actor="Ren%C3%A9e")["decisions"][0]["actor"] == "Renée"


def test_dashboard_counts(api, pdfs):
    api.act(api.upload(pdfs["valid"]), "approve")
    api.upload(pdfs["unknown_vendor"])
    api.upload(pdfs["corrupted"])
    board = api.get("/dashboard")
    assert (board["total"], board["ready_to_approve"]) == (3, 0)
    assert board["by_status"] == {"approved": 1, "needs_review": 1, "processing_failed": 1}
    assert board["open_critical"] == 2
    assert api.get("/invoices", search="harbor")["total"] == 1
    assert api.get("/invoices", search="%")["total"] == 0
    assert api.get("/invoices", status="approved")["total"] == 1
