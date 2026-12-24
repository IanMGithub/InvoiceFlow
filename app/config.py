"""Runtime settings. Everything configurable is read here and nowhere else."""

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parent.parent


class ConfigError(ValueError):
    """A setting has a value the application cannot use."""


@dataclass(frozen=True)
class Settings:
    database_path: Path = PROJECT_DIR / "invoiceflow.db"
    upload_dir: Path = PROJECT_DIR / "uploads"
    max_pdf_bytes: int = 10 * 1024 * 1024
    max_pdf_pages: int = 50

    # "rules" never leaves this machine. "openai" sends invoice text to OpenAI.
    extraction_provider: str = "rules"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    openai_timeout_seconds: int = 45

    # How to read 01/10/2025: MDY reads January 10, DMY reads 1 October.
    date_order: str = "MDY"
    supported_currencies: tuple[str, ...] = ("USD",)
    amount_tolerance_cents: int = 1
    price_tolerance_percent: Decimal = Decimal("0")
    default_actor: str = "local-reviewer"
    allowed_hosts: tuple[str, ...] = ("localhost", "127.0.0.1", "[::1]")

    def __post_init__(self):
        if self.extraction_provider not in {"rules", "openai"}:
            raise ConfigError("EXTRACTION_PROVIDER must be 'rules' or 'openai'.")
        if self.extraction_provider == "openai" and not self.openai_api_key:
            raise ConfigError(
                "EXTRACTION_PROVIDER is 'openai' but OPENAI_API_KEY is not set."
            )
        if self.date_order not in {"MDY", "DMY"}:
            raise ConfigError("DATE_ORDER must be 'MDY' or 'DMY'.")
        if self.amount_tolerance_cents < 0 or self.price_tolerance_percent < 0:
            raise ConfigError("Tolerances cannot be negative.")


def _list(value: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in value.split(",") if item.strip())


def load_settings() -> Settings:
    load_dotenv(PROJECT_DIR / ".env")
    env = {key: value.strip() for key, value in os.environ.items() if value.strip()}
    parsers = {
        "database_path": ("DATABASE_PATH", lambda v: PROJECT_DIR / v),
        "upload_dir": ("UPLOAD_DIR", lambda v: PROJECT_DIR / v),
        "max_pdf_bytes": ("MAX_PDF_BYTES", int),
        "extraction_provider": ("EXTRACTION_PROVIDER", str.lower),
        "openai_api_key": ("OPENAI_API_KEY", str),
        "openai_model": ("PDF_EXTRACTION_MODEL", str),
        "date_order": ("DATE_ORDER", str.upper),
        "supported_currencies": ("SUPPORTED_CURRENCIES", lambda v: _list(v.upper())),
        "amount_tolerance_cents": ("AMOUNT_TOLERANCE_CENTS", int),
        "price_tolerance_percent": ("PRICE_TOLERANCE_PERCENT", Decimal),
        "default_actor": ("DEFAULT_ACTOR", str),
        "allowed_hosts": ("ALLOWED_HOSTS", _list),
    }
    values = {}
    for field, (name, parse) in parsers.items():
        if name in env:
            try:
                values[field] = parse(env[name])
            except (ValueError, InvalidOperation) as exc:
                raise ConfigError(f"{name} has an invalid value.") from exc
    return Settings(**values)
