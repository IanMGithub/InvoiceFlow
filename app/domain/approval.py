"""What must be true before an invoice can be approved."""

from collections.abc import Iterable

from app.domain.types import CRITICAL


def blocking(exceptions: Iterable) -> list:
    """Critical exceptions nobody has dealt with yet."""
    return [e for e in exceptions if e.severity == CRITICAL and e.status == "open"]
