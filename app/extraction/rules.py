"""Extraction from labels and layout, with no external service.

It reads common invoice layouts: labelled fields, and a table with a header
row. When a layout does not fit, fields stay missing for a person to fill in.
"""

import re

from app.domain.normalize import CURRENCY_CODES, parse_date, parse_decimal
from app.extraction.base import RawField, RawInvoice
from app.extraction.document import Cell, DocumentText, Page

I = re.IGNORECASE
LABELS = {
    "invoice_number": [
        r"^(?:invoice|inv)\s*(?:no\b|nr\b|number|num\b|#|id\b)[\s.:#]*(.*)$",
        r"^(?:no\b|number)[\s.]*invoice[\s.:#]*(.*)$",
        r"^invoice\s*#?\s*((?=\S*\d)[\w][\w\-/]*)$",
        r"^(?:no|#)[\s.:#]*((?=\S*\d)[\w\-/]+)$",
    ],
    "invoice_date": [
        r"^(?:invoice|inv|issue|bill(?:ing)?)\s*date[\s.:]*(.*)$",
        r"^date\s*(?:of\s*issue|issued)[\s.:]*(.*)$",
        r"^date[\s.:]*(.*)$",
    ],
    "due_date": [
        r"^(?:payment\s*)?due\s*(?:date|on|by)?[\s.:]*(.*)$",
        r"^(?:pay|payable)\s*by[\s.:]*(.*)$",
    ],
    "po_number": [
        r"^(?:.*\s)?(po[-#]?\d[\w\-]*)$",
        r"^(?:p\.?\s?o\.?|purchase\s*order)(?!\s*box)\s*"
        r"(?:no\b|number|num\b|#|ref(?:erence)?\b)?[\s.:#]*(.*)$",
    ],
    "subtotal": [r"^sub[\s\-]*total[\s:]*(.*)$"],
    "tax": [
        r"^(?:sales\s*)?(?:tax|vat|gst|hst)\b(?!\s*(?:id|no|number|reg|invoice))"
        r"\s*(?:\(?\s*[\d.]+\s*%\s*\)?)?[\s:]*(.*)$",
        r"^(?:add\s*|tax(?:es)?\s*)\((?:[\d.]+\s*%\s*)?(?:vat|gst|tax)\s*(?:[\d.]+\s*%)?\s*\)[\s:]*(.*)$",
    ],
    "total": [
        r"^(?:grand\s*total|invoice\s*total)[\s:]*(.*)$",
        r"^(?:total\s*(?:amount\s*)?due|(?:amount|balance)\s*due)[\s:]*(.*)$",
        r"^total(?:\s*amount)?[\s:]*(.*)$",
    ],
    "shipping": [r"^(?:shipping|freight|delivery|handling)\b[^$\d]*(.*)$"],
    "discount": [r"^discount\b\s*(?:\(?\s*[\d.]+\s*%\s*\)?)?[\s:]*(.*)$"],
    "currency": [r"^currency[\s:]*([A-Za-z]{3})$"],
    "payment_terms": [r"^(?:payment\s*)?terms\s*:\s*(.+)$", r"^(net\s*\d{1,3}(?:\s*days)?)$"],
    "vendor_name": [r"^(?:from|vendor|supplier|seller|bill(?:ed)?\s*from|(?:remit|payable)\s*to)\s*:?\s*(.*)$"],
}
LABELS = {
    name: [re.compile(pattern, I) for pattern in patterns]
    for name, patterns in LABELS.items()
}
SUMMARY_LABELS = ("subtotal", "tax", "total", "shipping", "discount")
BILL_TO = re.compile(r"^(?:(?:bill|billed|ship|sold|invoice|issued)\s*to|customer|client)\b[\s:]*(.*)$", I)
CUSTOMER_ROW = re.compile(r"^(?:client|customer)(?:\s*name)?\s*:?$|^tin\s*:?$|^registered\s*address\s*:?$", I)
CONTACT = re.compile(r"@|www\.|https?:|\.com\b|\+?\d[\d\s().\-]{7,}$", I)
ADDRESS = re.compile(r"\d+\s+\w+.*(?:,|\b(?:st|street|ave|avenue|rd|road|blvd|suite|lane|drive)\b)", I)
EMAIL = re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+")
CODES = re.compile(rf"\b({CURRENCY_CODES})\b")
SYMBOL = re.compile(r"[$€£¥₱₹]")
MULTIPLIED = re.compile(r"^(\S+)\s*[x×@]\s*(\S+)$", I)

COLUMNS = {
    "ignored": r"no\.?|#|date|tax|vat|unit|uom",
    "item_code": r"sku|code|item\s*(?:code|no\.?|number|#)|product\s*(?:code|id)|part\s*(?:no\.?|number|#)",
    "description": r"(?:item\s*)?descriptions?|items?|item\s*/\s*service|services?|products?|details|particulars",
    "quantity": r"qty\.?|quantity|hours|hrs|units",
    "unit_price": r"(?:unit\s*)?(?:price|cost|rate)(?:\s*or\s*price)?|price\s*(?:per|/)\s*unit",
    "total": r"(?:line\s*)?(?:total|amount)|sub\s*-?total|extended(?:\s*price)?",
}
COLUMNS = {name: re.compile(f"(?:{pattern})$", I) for name, pattern in COLUMNS.items()}


NUMERIC = {"quantity", "unit_price", "total"}


def _raw(text: str, cell: Cell, page: Page, confidence="high", note=None) -> RawField:
    return RawField(text.strip(), confidence, page.number, cell.bbox, note)


def _label(cell: Cell, names) -> str | None:
    for name in names:
        if any(pattern.match(cell.text) for pattern in LABELS[name]):
            return name
    return None


def _is_date(text: str) -> bool:
    return parse_date(text)[0] is not None


def _is_reference(text: str) -> bool:
    return (
        bool(re.fullmatch(r"[A-Za-z]{0,8}\s?[\w\-/.#]{1,30}", text))
        and any(c.isdigit() for c in text)
        and not _is_date(text)
        and not SYMBOL.search(text)
    )


# What a value beside a label must look like. Dates only need a digit, so an
# impossible date is kept and reported instead of vanishing.
ACCEPTS = {
    "invoice_number": _is_reference,
    "po_number": _is_reference,
    "invoice_date": lambda text: any(c.isdigit() for c in text) and len(text) <= 30,
    "due_date": lambda text: any(c.isdigit() for c in text) and len(text) <= 30,
    "payment_terms": lambda text: len(text) <= 80,
    "currency": lambda text: True,
    "vendor_name": lambda text: any(c.isalpha() for c in text) and not CONTACT.search(text),
}
MAY_BE_BELOW = {"invoice_number", "po_number", "invoice_date", "due_date", "vendor_name"}


class RulesProvider:
    name = "rules"

    def extract(self, document: DocumentText) -> RawInvoice:
        table = _Table()
        header_cells: set[int] = set()
        for page in document.pages:
            header_cells |= table.read(page)

        result = RawInvoice(lines=table.lines)
        for name in LABELS:
            found = _labelled(document, name, header_cells)
            if found:
                result.fields[name] = found

        _combine_other_charges(result)
        _find_unlabelled_date(document, result)
        _find_vendor(document, result, header_cells)
        _find_terms(document, result)
        _find_currency(document, result)
        return result


def _labelled(document: DocumentText, name: str, header_cells) -> RawField | None:
    accepts = ACCEPTS.get(name, lambda text: parse_decimal(text) is not None)
    for pattern in LABELS[name]:
        found: list[RawField] = []
        for page in document.pages:
            for index, row in enumerate(page.rows):
                for position, cell in enumerate(row):
                    match = pattern.match(cell.text)
                    if not match or id(cell) in header_cells:
                        continue
                    value = _value_near(page, index, position, match.group(1), name, accepts)
                    if value:
                        found.append(value)
        if found:
            distinct = {value.text for value in found}
            chosen = found[-1] if name in SUMMARY_LABELS else found[0]
            if len(distinct) > 1:
                chosen.confidence = "low"
                chosen.note = f"The document shows several values: {', '.join(sorted(distinct))}."
            return chosen
    return None


def _value_near(page, index, position, remainder, name, accepts) -> RawField | None:
    row = page.rows[index]
    cell = row[position]
    remainder = remainder.strip(" :")
    if remainder:
        return _raw(remainder, cell, page) if accepts(remainder) else None
    for neighbour in row[position + 1:]:
        text = neighbour.text.strip(" :")
        if text:
            if accepts(text):
                return _raw(text, neighbour, page)
            break
    if name in MAY_BE_BELOW:
        for below in page.rows[index + 1:index + 3]:
            for candidate in below:
                close = candidate.y0 - cell.y1 < 2 * cell.height
                if close and candidate.overlaps_x(cell) and accepts(candidate.text):
                    if _label(candidate, LABELS) is None:
                        return _raw(candidate.text, candidate, page, "medium")
    return None


def _combine_other_charges(result: RawInvoice) -> None:
    shipping = result.fields.pop("shipping", None)
    discount = result.fields.pop("discount", None)
    if discount and not discount.text.startswith(("-", "(")):
        discount.text = f"-{discount.text}"
    if shipping and discount:
        total = parse_decimal(shipping.text) + parse_decimal(discount.text)
        result.fields["other_charges"] = RawField(
            str(total), "medium", shipping.page, shipping.bbox,
            f"Shipping {shipping.text} and discount {discount.text} combined.",
        )
    elif shipping or discount:
        result.fields["other_charges"] = shipping or discount


def _find_unlabelled_date(document: DocumentText, result: RawInvoice) -> None:
    if "invoice_date" in result.fields:
        return
    due = result.fields.get("due_date")
    for page in document.pages[:1]:
        for row in page.rows:
            for cell in row:
                if _is_date(cell.text) and not (due and due.bbox == cell.bbox):
                    result.fields["invoice_date"] = _raw(
                        cell.text, cell, page, "medium",
                        "This date has no label. It was assumed to be the invoice date.",
                    )
                    return


def _find_vendor(document: DocumentText, result: RawInvoice, header_cells) -> None:
    page = document.pages[0]
    customer = _customer_cells(page)
    if "vendor_name" not in result.fields:
        candidates = [
            cell
            for row in page.rows
            for cell in row
            if cell.y0 < page.height * 0.35
            and id(cell) not in customer | header_cells
            and _could_be_a_name(cell)
        ]
        if not candidates:
            return
        cell = max(candidates, key=lambda c: (round(c.height), -c.y0))
        result.fields["vendor_name"] = _raw(
            cell.text, cell, page, "medium",
            "No label names the vendor. This is the most prominent text at the top.",
        )

    name = result.fields["vendor_name"]
    name_cell = Cell(name.text, *name.bbox)
    for row in page.rows:
        for cell in row:
            if id(cell) in customer:
                continue
            email = EMAIL.search(cell.text)
            if email and "vendor_contact" not in result.fields:
                result.fields["vendor_contact"] = _raw(email.group(), cell, page, "medium")
            near = 0 <= cell.y0 - name_cell.y0 < 5 * name_cell.height
            if (
                near
                and cell.overlaps_x(name_cell)
                and ADDRESS.search(cell.text)
                and "vendor_address" not in result.fields
            ):
                result.fields["vendor_address"] = _raw(cell.text, cell, page, "medium")


def _customer_cells(page: Page) -> set[int]:
    """Cells in the "bill to" block. That is us, not the vendor."""
    found = set()
    for index, row in enumerate(page.rows):
        for position, cell in enumerate(row):
            if CUSTOMER_ROW.match(cell.text):
                found |= {id(value) for value in row[position:position + 2]}
            elif BILL_TO.match(cell.text):
                found.add(id(cell))
                bottom = cell.y1
                for below in page.rows[index + 1:]:
                    for candidate in below:
                        if candidate.overlaps_x(cell) and candidate.y0 - bottom < 2.5 * cell.height:
                            found.add(id(candidate))
                            bottom = max(bottom, candidate.y1)
    return found


def _could_be_a_name(cell: Cell) -> bool:
    text = cell.text
    letters = sum(c.isalpha() for c in text)
    return (
        letters >= 3
        and letters >= 0.6 * len(text.replace(" ", ""))
        and len(text) <= 60
        and not re.search(r"\binvoice\b|logo|your\s*company|i n v o i c e|slogan|tax\s*id", text, I)
        and not CONTACT.search(text)
        and not ADDRESS.search(text)
        and not _is_date(text)
        and not text.endswith(":")
        and _label(cell, LABELS) is None
        and not any(pattern.match(text) for pattern in COLUMNS.values())
    )


def _find_terms(document: DocumentText, result: RawInvoice) -> None:
    if "payment_terms" in result.fields:
        return
    pattern = re.compile(r"\bnet\s*\d{1,3}\b|\bdue\s+(?:up)?on\s+receipt\b|\bwithin\s+\d{1,3}\s+days\b", I)
    for page in document.pages:
        for row in page.rows:
            for cell in row:
                match = pattern.search(cell.text)
                if match:
                    result.fields["payment_terms"] = _raw(match.group(), cell, page, "medium")
                    return


def _find_currency(document: DocumentText, result: RawInvoice) -> None:
    if "currency" in result.fields:
        return
    text = document.layout_text()
    codes = set(CODES.findall(text))
    if len(codes) == 1:
        result.fields["currency"] = RawField(codes.pop(), "high")
        return
    symbols = set(SYMBOL.findall(text))
    if len(symbols) == 1 and not codes:
        symbol = symbols.pop()
        note = "Assumed US dollars from the $ sign." if symbol == "$" else None
        result.fields["currency"] = RawField(symbol, "medium", note=note)


class _Table:
    """Reads line items, carrying the columns over to following pages."""

    def __init__(self):
        self.columns: list[tuple[str, Cell]] = []
        self.lines: list[dict[str, RawField]] = []
        self.finished = False

    def read(self, page: Page) -> set[int]:
        header_ids: set[int] = set()
        loose: list[Cell] = []  # description text not yet attached to a line
        last_bottom = None
        inside = bool(self.columns) and not self.finished

        for row in page.rows:
            columns = self._header(row)
            if columns:
                self.columns, inside, self.finished = columns, True, False
                header_ids |= {id(cell) for cell in row}
                loose, last_bottom = [], None
                continue
            if not inside:
                continue
            if self.lines and any(_label(cell, SUMMARY_LABELS) for cell in row):
                self.finished = True
                break

            line = self._line(row, page)
            if not line:
                continue
            has_amount = line.keys() & NUMERIC
            if has_amount:
                if "description" not in line and loose:
                    text_cell = loose.pop()
                    if row[0].middle - text_cell.middle < 1.5 * text_cell.height:
                        line["description"] = _raw(text_cell.text, text_cell, page)
                if "description" in line or "item_code" in line:
                    self.lines.append(line)
                    last_bottom = max(cell.y1 for cell in row)
                    loose = []
            elif "description" in line:
                cell = next(c for c in row if c.text == line["description"].text)
                previous = self.lines[-1] if self.lines else None
                wrapped = last_bottom is not None and cell.y0 - last_bottom < 0.4 * cell.height
                if previous and wrapped and "description" in previous:
                    previous["description"].text += f" {cell.text}"
                    last_bottom = cell.y1
                else:
                    loose.append(cell)
        return header_ids

    @staticmethod
    def _header(row: list[Cell]) -> list[tuple[str, Cell]] | None:
        columns = []
        for cell in row:
            for name, pattern in COLUMNS.items():
                if pattern.match(cell.text.strip(" :")):
                    columns.append((name, cell))
                    break
        names = {name for name, _ in columns}
        described = names & {"description", "item_code"}
        numeric = names & NUMERIC
        return columns if described and numeric and len(columns) >= 2 else None

    def _line(self, row: list[Cell], page: Page) -> dict[str, RawField]:
        line: dict[str, RawField] = {}
        for cell in row:
            combined = MULTIPLIED.match(cell.text)
            if combined and all(parse_decimal(part) is not None for part in combined.groups()):
                first, second = combined.groups()
                price, quantity = (first, second) if SYMBOL.search(first) else (second, first)
                line["unit_price"] = _raw(price, cell, page)
                line["quantity"] = _raw(quantity, cell, page)
                continue
            is_row_number = re.fullmatch(r"\d{1,3}\s*[.)]", cell.text)
            is_number = bool(is_row_number) or parse_decimal(cell.text) is not None
            if not is_number and any(c.isdigit() for c in cell.text):
                # "$150.00/cs" under Price is a price nobody could read, not
                # text to drop. Keeping it means it gets reported.
                name, header = min(self.columns, key=lambda item: self._distance(cell, item[1]))
                described = [h for n, h in self.columns if n == "description"]
                clear = "description" in line or not any(cell.overlaps_x(h) for h in described)
                if name in NUMERIC and cell.overlaps_x(header) and clear and name not in line:
                    line[name] = _raw(cell.text, cell, page)
                    continue
            allowed = [
                (name, header)
                for name, header in self.columns
                if name == "item_code" or (name != "description") == is_number
            ]
            if not allowed:
                continue
            name, _header = min(allowed, key=lambda item: self._distance(cell, item[1]))
            if name != "ignored" and name not in line:
                line[name] = _raw(cell.text, cell, page)
        return line

    @staticmethod
    def _distance(cell: Cell, header: Cell) -> tuple[float, float]:
        gap = max(0.0, header.x0 - cell.x1, cell.x0 - header.x1)
        centers = abs((cell.x0 + cell.x1) - (header.x0 + header.x1)) / 2
        return gap, centers
