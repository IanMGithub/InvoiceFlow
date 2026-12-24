from types import SimpleNamespace

import pymupdf
import pytest

from app.config import ConfigError, Settings
from app.extraction.base import ExtractionError
from app.extraction.document import DocumentError, read_document
from app.extraction.interpret import interpret
from app.extraction.openai_provider import InvoiceFields, LineFields, OpenAIProvider
from app.extraction.registry import build_providers
from app.extraction.rules import RulesProvider
from tests.helpers import make_pdf


def pdf(items, pages=None, **save) -> bytes:
    """A PDF with text at exact positions: (x, y, text) or (x, y, text, size)."""
    document = pymupdf.open()
    for page_items in pages or [items]:
        page = document.new_page()
        for x, y, text, *size in page_items:
            page.insert_text((x, y), text, fontsize=size[0] if size else 10)
    return document.tobytes(**save)


def read(data: bytes):
    return interpret(RulesProvider().extract(read_document(data, 50)), "MDY")


TABLE_HEADER = [(50, 200, "Description"), (300, 200, "Qty"), (380, 200, "Price"), (480, 200, "Total")]


def test_missing_values_are_absent_and_zero_is_zero():
    result = read(pdf([(50, 50, "Invoice No. 7"), (50, 80, "Tax (0%)"), (200, 80, "$0"), (50, 100, "Total Due")]))
    assert result.values["tax_cents"] == 0
    assert result.values.get("total_cents") is None
    assert result.values.get("vendor_name") is None


def test_the_customer_is_never_taken_for_the_vendor():
    result = read(pdf([(50, 50, "INVOICE", 20), (50, 100, "Bill to:"), (50, 116, "Maple Street Clinic", 14)]))
    assert "vendor_name" not in result.values


def test_wrapped_descriptions_and_offset_rows():
    result = read(pdf(TABLE_HEADER + [
        (50, 220, "Office chair"), (300, 220, "2"), (380, 220, "$50.00"), (480, 220, "$100.00"),
        (50, 231, "with arm rests"),
        (50, 255, "Desk"), (300, 261, "1"), (380, 261, "$80.00"), (480, 261, "$80.00"),
        (380, 300, "Total"), (480, 300, "$180.00"),
    ]))
    assert [values["description"] for values, _ in result.lines] == ["Office chair with arm rests", "Desk"]


def test_tables_continue_on_the_next_page():
    row = lambda y, name: [(50, y, name), (300, y, "1"), (380, y, "$5.00"), (480, y, "$5.00")]
    result = read(pdf(None, pages=[
        TABLE_HEADER + row(220, "First"),
        row(60, "Second") + [(380, 100, "Total"), (480, 100, "$10.00")],
    ]))
    assert [values["description"] for values, _ in result.lines] == ["First", "Second"]
    assert result.values["total_cents"] == 1000


def test_bank_details_do_not_become_line_items():
    result = read(pdf(TABLE_HEADER + [
        (50, 220, "Work"), (300, 220, "1"), (380, 220, "$5.00"), (480, 220, "$5.00"),
        (380, 250, "Total"), (480, 250, "$5.00"), (50, 300, "Account Number"), (300, 300, "0123 4567"),
    ]))
    assert len(result.lines) == 1


def test_shipping_and_discount_are_combined():
    result = read(pdf([(50, 50, "Subtotal"), (200, 50, "$100.00"), (50, 70, "Shipping"), (200, 70, "$15.00"),
                       (50, 90, "Discount (5%)"), (200, 90, "$5.00"), (50, 110, "Total"), (200, 110, "$110.00")]))
    assert result.values["other_charges_cents"] == 1000


def test_conflicting_labels_are_uncertain():
    result = read(pdf([(50, 50, "Invoice No. 7"), (300, 50, "Invoice No. 8")]))
    assert result.meta["invoice_number"]["confidence"] == "low"


def test_letter_spaced_text_is_joined():
    result = read(pdf([(50, 50, "I N V O I C E  N O . 1 2 3 4")]))
    assert result.values["invoice_number"] == "1234"


def test_evidence_is_kept():
    meta = read(make_pdf()).meta["total_cents"]
    assert (meta["raw"], meta["page"], meta["confidence"]) == ("$2,268.00", 1, "high")
    assert len(meta["bbox"]) == 4


def test_unreadable_documents():
    locked = pdf([(50, 50, "x")], encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="a", owner_pw="b")
    for data, code in ((locked, "PDF_ENCRYPTED"), (b"nope", "PDF_UNREADABLE"), (b"%PDF-1.7 junk", "PDF_UNREADABLE")):
        with pytest.raises(DocumentError) as error:
            read_document(data, 50)
        assert error.value.code == code
    with pytest.raises(DocumentError) as error:
        read_document(pdf(None, pages=[[(9, 9, "x")]] * 3), 2)
    assert error.value.code == "PDF_TOO_LONG"


class FakeOpenAI:
    def __init__(self, result):
        self.result, self.sent = result, None
        self.chat = SimpleNamespace(completions=SimpleNamespace(parse=self.parse))

    def parse(self, **request):
        self.sent = request
        if isinstance(self.result, Exception):
            raise self.result
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(parsed=self.result))])


def openai_fields(**values):
    return InvoiceFields(**{**dict.fromkeys(InvoiceFields.model_fields), "line_items": [], **values})


def test_openai_values_that_are_not_in_the_document_are_not_trusted():
    fake = FakeOpenAI(openai_fields(
        invoice_number="INV-2001", total="$2,268.00", po_number="PO-7777", tax="$68.00",
        line_items=[LineFields(item_code=None, description="Black toner", quantity="6",
                               unit_price="$150.00", total="$900.00")],
    ))
    result = OpenAIProvider("key", "model", 5, client=fake).extract(read_document(make_pdf(), 50))
    assert result.fields["invoice_number"].confidence == "high"
    assert result.fields["invoice_number"].bbox
    assert result.fields["po_number"].confidence == "low"  # invented
    assert result.fields["tax"].confidence == "low"  # really $168.00
    assert "vendor_name" not in result.fields
    assert result.lines[0]["description"].page == 1


def test_openai_failures_do_not_leak_details():
    provider = OpenAIProvider("key", "model", 5, client=FakeOpenAI(RuntimeError("invoice text and key")))
    with pytest.raises(ExtractionError) as error:
        provider.extract(read_document(make_pdf(), 50))
    assert "key" not in error.value.message


def test_a_key_alone_never_enables_openai():
    assert [p.name for p in build_providers(Settings(openai_api_key="key"))] == ["rules"]
    enabled = Settings(openai_api_key="key", extraction_provider="openai")
    assert [p.name for p in build_providers(enabled)] == ["openai", "rules"]
    with pytest.raises(ConfigError):
        Settings(extraction_provider="openai")
