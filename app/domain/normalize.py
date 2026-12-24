"""Turn text from documents into typed values and comparison keys.

Nothing here guesses. Text that cannot be read as the requested type gives
None, and the caller keeps the original text.
"""

import re
import unicodedata
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

COMPANY_SUFFIXES = {
    "inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation",
    "co", "company", "plc", "gmbh", "llp", "lp",
}
CURRENCY_SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₱": "PHP", "₹": "INR"}
CURRENCY_CODES = "USD|EUR|GBP|CAD|AUD|NZD|INR|JPY|PHP|CHF|SGD|MXN"
LARGEST_AMOUNT = Decimal("1000000000000")
# Characters commonly confused when a number is typed or scanned.
LOOKALIKES = str.maketrans({"o": "0", "i": "1", "l": "1", "s": "5", "b": "8"})


def clean_text(value) -> str | None:
    """Trimmed, single-spaced text. Blank becomes None, meaning missing."""
    if value is None:
        return None
    text = " ".join(unicodedata.normalize("NFKC", str(value)).split())
    return text or None


def vendor_key(name: str | None) -> str | None:
    """Compare vendor names ignoring case, punctuation and company suffix."""
    text = clean_text(name)
    if text is None:
        return None
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    words = re.sub(r"[^\w\s]", " ", folded.replace("&", " and ").replace(".", "")).split()
    while len(words) > 1 and words[-1] in COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words) or None


def reference_key(value: str | None) -> str | None:
    """Compare invoice and PO numbers ignoring case, spaces and separators.

    Letters, digits and leading zeros stay: INV-001 and INV-01 are different.
    """
    text = clean_text(value)
    if text is None:
        return None
    return re.sub(r"[\W_]", "", text.casefold()) or None


def lookalike_key(key: str) -> str:
    return key.translate(LOOKALIKES)


def parse_decimal(value) -> Decimal | None:
    """Read 1,234.50, $1,234.50, (12.00) or 1.234,50. None if unreadable."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, Decimal)):
        number = Decimal(value)
        return number if number.is_finite() else None

    text = clean_text(value)
    if text is None:
        return None
    negative = bool(re.fullmatch(r"\(.*\)", text))
    text = text.strip("()")
    text = re.sub(rf"^(?:{CURRENCY_CODES})\b|\b(?:{CURRENCY_CODES})$", "", text).strip()
    text = re.sub(r"\s*[$€£¥₱₹]\s*", "", text).replace("−", "-").strip()
    if text.startswith("-") or text.endswith("-"):
        negative, text = True, text.strip("-")
    if not re.fullmatch(r"\d[\d.,]*|\.\d+", text):
        return None

    comma, dot = text.rfind(","), text.rfind(".")
    if comma > dot and not re.fullmatch(r"\d{1,3}(,\d{3})+", text):
        # The comma is the decimal separator: 1.234,50 or 12,5
        if not re.fullmatch(r"(\d+|\d{1,3}(\.\d{3})+),\d{1,4}", text):
            return None
        text = text.replace(".", "").replace(",", ".")
    elif "," in text:
        if not re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", text):
            return None
        text = text.replace(",", "")
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    if number > LARGEST_AMOUNT:
        return None
    return -number if negative else number


def to_cents(amount: Decimal) -> int:
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def parse_cents(value) -> int | None:
    amount = parse_decimal(value)
    return None if amount is None else to_cents(amount)


def format_cents(cents: int | None) -> str | None:
    if cents is None:
        return None
    sign = "-" if cents < 0 else ""
    return f"{sign}{abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def format_number(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def parse_currency(value) -> str | None:
    text = clean_text(value)
    if text is None:
        return None
    if text in CURRENCY_SYMBOLS:
        return CURRENCY_SYMBOLS[text]
    return text.upper() if re.fullmatch(r"[A-Za-z]{3}", text) else None


def parse_date(value, date_order: str = "MDY") -> tuple[date | None, bool]:
    """Return the date, and whether the text could mean a different day."""
    if isinstance(value, date):
        return value, False
    text = clean_text(value)
    if text is None:
        return None, False
    text = re.sub(r"(?<=\d)(st|nd|rd|th)\b", "", text, flags=re.I)
    text = re.sub(r"^(mon|tues?|wed(nes)?|thu(rs)?|fri|sat(ur)?|sun)(day)?,?\s+", "", text, flags=re.I)

    match = re.fullmatch(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", text)
    if match:
        return _build_date(*map(int, match.groups())), False

    match = re.fullmatch(r"(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})", text)
    if match:
        first, second, year = map(int, match.groups())
        year += 2000 if year < 100 else 0
        month_first = _build_date(year, first, second)
        day_first = _build_date(year, second, first)
        if month_first and day_first:
            chosen = month_first if date_order == "MDY" else day_first
            return chosen, month_first != day_first
        return month_first or day_first, False

    words = re.sub(r"[,.\-/]", " ", text).split()
    for pattern in ("%d %B %Y", "%d %b %Y", "%B %d %Y", "%b %d %Y"):
        try:
            return datetime.strptime(" ".join(words), pattern).date(), False
        except ValueError:
            continue
    return None, False


def _build_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None
