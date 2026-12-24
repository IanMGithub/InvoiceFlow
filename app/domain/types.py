"""Plain data passed between the rules. No database, no HTTP."""

from dataclasses import asdict, dataclass, field
from datetime import date
from decimal import Decimal

CRITICAL = "critical"  # blocks approval
WARNING = "warning"  # shown, does not block


@dataclass
class Finding:
    """One problem found by one rule."""

    code: str
    category: str  # extraction, validation, vendor, duplicate or purchase_order
    severity: str
    message: str
    field: str | None = None
    line: int | None = None  # position on the invoice, starting at 1
    expected: str | None = None
    actual: str | None = None
    recommendation: str | None = None
    # A waivable critical finding may be accepted by a person with a reason.
    # The others can only be fixed.
    waivable: bool = True
    related_invoice_id: int | None = None

    @property
    def fingerprint(self) -> str:
        """The same problem in the same place, whatever its current values."""
        return ":".join(
            str(part or "")
            for part in (self.code, self.field, self.line, self.related_invoice_id)
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class LineData:
    position: int
    item_code: str | None = None
    description: str | None = None
    quantity: Decimal | None = None
    unit_price: Decimal | None = None
    total_cents: int | None = None
    meta: dict = field(default_factory=dict)
    # Set when a person chose the PO line; the matcher leaves it alone.
    manual_po_line_id: int | None = None


@dataclass
class InvoiceData:
    invoice_number: str | None = None
    vendor_name: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    po_number: str | None = None
    subtotal_cents: int | None = None
    tax_cents: int | None = None
    other_charges_cents: int | None = None
    total_cents: int | None = None
    currency: str | None = None
    lines: list[LineData] = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    @property
    def goods_cents(self) -> int | None:
        """The amount before tax and other charges, for comparing with a PO."""
        if self.subtotal_cents is not None:
            return self.subtotal_cents
        if self.lines and all(line.total_cents is not None for line in self.lines):
            return sum(line.total_cents for line in self.lines)
        if self.total_cents is None:
            return None
        return self.total_cents - (self.tax_cents or 0) - (self.other_charges_cents or 0)


@dataclass
class VendorData:
    id: int
    name: str
    aliases: list[str]


@dataclass
class PoLineData:
    id: int
    item_code: str
    description: str
    quantity: Decimal
    unit_price: Decimal
    billed_quantity: Decimal = Decimal(0)  # on approved invoices


@dataclass
class PoData:
    id: int
    po_number: str
    vendor_id: int
    vendor_name: str
    currency: str
    total_cents: int
    status: str
    lines: list[PoLineData]
    billed_cents: int = 0  # on approved invoices, before tax
    pending_invoice_ids: list[int] = field(default_factory=list)
    # Approved invoices whose quantities or amounts cannot be counted.
    uncounted_invoice_ids: list[int] = field(default_factory=list)


@dataclass
class OtherInvoice:
    """An invoice already in the system, for duplicate checks."""

    id: int
    vendor_id: int | None
    vendor_key: str | None
    number: str | None
    number_key: str | None
    invoice_date: date | None
    total_cents: int | None
    status: str


@dataclass(frozen=True)
class RuleSettings:
    today: date
    supported_currencies: tuple[str, ...] = ("USD",)
    amount_tolerance_cents: int = 1
    price_tolerance_percent: Decimal = Decimal(0)
