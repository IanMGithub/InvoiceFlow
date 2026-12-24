"""Create the sample PDF invoices in fixtures/pdfs.

    python scripts/generate_test_pdfs.py

The invoice content is the same every time. Vendors and orders are fictional and match
fixtures/vendors.json and fixtures/purchase_orders.json.
"""

import sys
from pathlib import Path

import pymupdf

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "fixtures" / "pdfs"

VALID = {
    "vendor": "Northstar Office Supply",
    "number": "INV-2001",
    "date": "March 3, 2026",
    "due": "April 2, 2026",
    "po": "PO-1001",
    "lines": [
        ("PAPER-A4", "A4 paper cases", "10", "$120.00", "$1,200.00"),
        ("TONER-BK", "Black toner", "6", "$150.00", "$900.00"),
    ],
    "subtotal": "$2,100.00",
    "tax": "$168.00",
    "total": "$2,268.00",
}


def variant(**changes) -> dict:
    return {**VALID, **changes}


SAMPLES = {
    "valid": VALID,
    "missing_invoice_number": variant(number=None),
    "missing_vendor": variant(vendor=None, number="INV-2003"),
    "invalid_date": variant(number="INV-2004", date="February 31, 2026"),
    "ambiguous_date": variant(number="INV-2005", date="03/04/2026"),
    "due_before_invoice": variant(number="INV-2006", due="March 1, 2026"),
    "total_mismatch": variant(number="INV-2007", total="$2,628.00"),
    "line_total_mismatch": variant(
        number="INV-2008",
        lines=[
            ("PAPER-A4", "A4 paper cases", "10", "$120.00", "$1,250.00"),
            ("TONER-BK", "Black toner", "6", "$150.00", "$900.00"),
        ],
        subtotal="$2,150.00", tax="$172.00", total="$2,322.00",
    ),
    "same_number_different_file": variant(due="April 3, 2026"),
    "same_amount_new_number": variant(number="INV-2901"),
    "unknown_po": variant(number="INV-2010", po="PO-9999"),
    "no_po": variant(number="INV-2011", po=None),
    "po_of_other_vendor": variant(number="INV-2012", vendor="Southstar Office Supply"),
    "quantity_over_po": variant(
        number="INV-2013",
        lines=[
            ("PAPER-A4", "A4 paper cases", "12", "$120.00", "$1,440.00"),
            ("TONER-BK", "Black toner", "6", "$150.00", "$900.00"),
        ],
        subtotal="$2,340.00", tax="$187.20", total="$2,527.20",
    ),
    "price_over_po": variant(
        number="INV-2014",
        lines=[
            ("PAPER-A4", "A4 paper cases", "10", "$125.00", "$1,250.00"),
            ("TONER-BK", "Black toner", "6", "$150.00", "$900.00"),
        ],
        subtotal="$2,150.00", tax="$172.00", total="$2,322.00",
    ),
    "partial_delivery": variant(
        number="INV-2015", date="March 10, 2026", due="April 9, 2026",
        lines=[("PAPER-A4", "A4 paper cases", "4", "$120.00", "$480.00")],
        subtotal="$480.00", tax="$38.40", total="$518.40",
    ),
    "unknown_vendor": variant(number="INV-2016", vendor="Harbor Lane Trading", po=None),
}


def build_pdf(sample: dict) -> bytes:
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)

    def put(x, y, text, size=10, bold=False):
        page.insert_text((x, y), text, fontsize=size, fontname="hebo" if bold else "helv")

    put(400, 70, "INVOICE", 22, bold=True)
    if sample["vendor"]:
        put(50, 60, "From:", 9)
        put(50, 76, sample["vendor"], 13, bold=True)
        put(50, 92, "400 Harbor Road, Springfield", 9)
        put(50, 105, "billing@example.com", 9)
    put(50, 150, "Bill to:", 9)
    put(50, 166, "Maple Street Clinic")
    put(50, 180, "12 Maple Street, Springfield", 9)

    y = 150
    for label, key in (
        ("Invoice number:", "number"), ("Invoice date:", "date"),
        ("Due date:", "due"), ("PO number:", "po"),
    ):
        if sample[key]:
            put(350, y, label)
            put(460, y, sample[key])
            y += 16

    columns = (50, 140, 340, 410, 500)
    for x, title in zip(columns, ("Item code", "Description", "Qty", "Unit price", "Total")):
        put(x, 250, title, bold=True)
    page.draw_line((50, 256), (560, 256))
    y = 274
    for line in sample["lines"]:
        for x, value in zip(columns, line):
            put(x, y, value)
        y += 20
    y += 14
    for label, key in (("Subtotal", "subtotal"), ("Tax (8%)", "tax"), ("Total", "total")):
        if sample[key]:
            put(410, y, label, bold=key == "total")
            put(500, y, sample[key], bold=key == "total")
            y += 18
    put(50, 720, "Payment terms: Net 30", 9)
    return document.tobytes(no_new_id=True)


def build_scan(source: bytes) -> bytes:
    """The same page as a picture, like a scanner produces: no text at all."""
    with pymupdf.open(stream=source, filetype="pdf") as original:
        picture = original[0].get_pixmap(dpi=110).tobytes("png")
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_image(page.rect, stream=picture)
    return document.tobytes(no_new_id=True)


def build_all() -> dict[str, bytes]:
    files = {name: build_pdf(sample) for name, sample in SAMPLES.items()}
    files["scanned"] = build_scan(files["valid"])
    files["corrupted"] = files["valid"][:200] + b"\x00damaged\x00" * 20
    return files


def main() -> int:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, data in build_all().items():
        (OUTPUT_DIR / f"{name}.pdf").write_bytes(data)
        print(f"fixtures/pdfs/{name}.pdf")
    return 0


if __name__ == "__main__":
    sys.exit(main())
