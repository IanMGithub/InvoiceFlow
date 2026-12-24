"""The contract between extraction providers and the rest of the system.

A provider copies text out of a document. It never converts, calculates or
fills gaps: a field it cannot find is simply absent. Typed values are made
from its output in interpret.py, the same way for every provider.
"""

from dataclasses import asdict, dataclass, field
from typing import Protocol

from app.extraction.document import DocumentText

HEADER_FIELDS = (
    "vendor_name", "vendor_address", "vendor_contact", "invoice_number",
    "invoice_date", "due_date", "po_number", "subtotal", "tax",
    "other_charges", "total", "currency", "payment_terms",
)
LINE_FIELDS = ("item_code", "description", "quantity", "unit_price", "total")

# high: labelled in the document. medium: inferred from layout.
# low: a person must confirm it. provided: typed or sent as structured data.
CONFIDENCE_LEVELS = ("high", "medium", "low", "provided")


@dataclass
class RawField:
    text: str
    confidence: str = "high"
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    note: str | None = None


@dataclass
class RawInvoice:
    fields: dict[str, RawField] = field(default_factory=dict)
    lines: list[dict[str, RawField]] = field(default_factory=list)

    def is_empty(self) -> bool:
        return not self.fields and not self.lines

    def to_dict(self) -> dict:
        return asdict(self)


class ExtractionError(Exception):
    """The provider could not run. Safe to show to a user."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class ExtractionProvider(Protocol):
    name: str

    def extract(self, document: DocumentText) -> RawInvoice: ...
