from datetime import date
from decimal import Decimal

import pytest

from app.domain.normalize import (
    parse_cents, parse_currency, parse_date, parse_decimal, reference_key, vendor_key,
)


@pytest.mark.parametrize("text,expected", [
    ("1,234.50", "1234.50"), ("$1,234.50", "1234.50"), ("USD 12.00", "12.00"), ("12 USD", "12"),
    ("(12.00)", "-12.00"), ("-$5", "-5"), ("$-5", "-5"), ("1.234,50", "1234.50"), ("12,5", "12.5"),
    ("0", "0"), ("0.0125", "0.0125"), ("1,234", "1234"), ("₱5,000", "5000"), (Decimal("3"), "3"),
])
def test_numbers(text, expected):
    assert parse_decimal(text) == Decimal(expected)


@pytest.mark.parametrize("text", [
    None, "", "  ", "n/a", "12 34", "1,23,456", "0123 4567 8901", "1.2.3", "NaN", "Infinity",
    True, "9" * 40, "12abc", "$", "-",
])
def test_unreadable_numbers_are_missing_not_zero(text):
    assert parse_decimal(text) is None


def test_cents_round_half_up():
    assert [parse_cents(v) for v in ("0.005", "1.005", "2.675", "19.99")] == [1, 101, 268, 1999]


@pytest.mark.parametrize("text,expected,ambiguous", [
    ("2026-03-04", date(2026, 3, 4), False), ("03/04/2026", date(2026, 3, 4), True),
    ("13/04/2026", date(2026, 4, 13), False), ("04/04/2026", date(2026, 4, 4), False),
    ("March 3rd, 2026", date(2026, 3, 3), False), ("3 Mar 2026", date(2026, 3, 3), False),
    ("Sept 5, 2026", None, False), ("February 31, 2026", None, False), ("soon", None, False),
])
def test_dates(text, expected, ambiguous):
    assert parse_date(text) == (expected, ambiguous)


def test_day_first_dates():
    assert parse_date("03/04/2026", "DMY") == (date(2026, 4, 3), True)


def test_vendor_names():
    same = {"Northstar Office Supply", "NORTHSTAR OFFICE SUPPLY, LLC", " Northstar  Office Supply Inc. "}
    assert {vendor_key(name) for name in same} == {"northstar office supply"}
    assert vendor_key("Smith & Co.") == vendor_key("Smith and Company")
    assert vendor_key("Northstar") != vendor_key("Southstar")
    assert vendor_key("Co") == "co"


def test_references_keep_meaningful_differences():
    assert reference_key("INV-1001") == reference_key(" inv 1001 ")
    assert reference_key("INV-001") != reference_key("INV-01")
    assert reference_key("--") is None


def test_currency():
    assert [parse_currency(v) for v in ("$", "usd", "€", "dollars")] == ["USD", "USD", "EUR", None]
