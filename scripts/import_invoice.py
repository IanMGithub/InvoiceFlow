"""Import invoices from files: python -m scripts.import_invoice FILE [FILE ...]

Accepts PDF, and JSON in the API's format or the prototype's.
"""

import json
import sys
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.api.schemas import StructuredInvoiceIn
from app.config import load_settings
from app.db import make_engine, upgrade_database
from app.errors import AppError
from app.extraction.registry import build_providers
from app.services.ingestion import ingest_pdf, ingest_structured
from app.services.structured import payload_from_prototype
from app.storage import FileStorage


def import_file(session, settings, storage, path: Path):
    data = path.read_bytes()
    actor = settings.default_actor
    if path.suffix.lower() != ".json":
        return ingest_pdf(
            session, settings, storage, build_providers(settings),
            file_name=path.name, data=data, actor=actor, source_type="command_line",
        )
    content = json.loads(data)
    if not isinstance(content, dict):
        raise ValueError("The file must contain one JSON object.")
    if "line_items" in content or "stated_total_cents" in content:
        content = payload_from_prototype(content)
    payload = StructuredInvoiceIn(**content).model_dump(exclude_none=True)
    return ingest_structured(
        session, settings, storage, payload=payload, name=path.name, actor=actor, source_type="command_line",
    )


def main(arguments: list[str]) -> int:
    if not arguments:
        print(__doc__, file=sys.stderr)
        return 2
    settings = load_settings()
    upgrade_database(settings.database_path)
    storage = FileStorage(settings.upload_dir)
    failures = 0
    with Session(make_engine(settings.database_path)) as session:
        for name in arguments:
            try:
                invoice, created = import_file(session, settings, storage, Path(name))
                open_count = sum(e.status == "open" for e in invoice.exceptions)
                prefix = "" if created else "already received, "
                print(f"{name}: invoice #{invoice.id}, {prefix}{invoice.status}, {open_count} open exception(s)")
            except AppError as exc:
                failures += 1
                print(f"{name}: {exc.message}", file=sys.stderr)
            except ValidationError as exc:
                failures += 1
                print(f"{name}: {exc.error_count()} value(s) are not valid.", file=sys.stderr)
            except (OSError, ValueError) as exc:
                failures += 1
                print(f"{name}: {exc}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
