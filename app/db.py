"""Engine setup, shared column types and migrations."""

import os
import shutil
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import DateTime, String, create_engine, event
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.types import TypeDecorator

from app.config import PROJECT_DIR


class Base(DeclarativeBase):
    pass


class DecimalText(TypeDecorator):
    """Exact decimals. SQLite would otherwise store them as floating point."""

    impl = String
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else format(Decimal(value), "f")

    def process_result_value(self, value, dialect):
        return None if value is None else Decimal(value)


class UtcDateTime(TypeDecorator):
    """SQLite drops time zones, so attach UTC again when reading."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        if value is None or value.tzinfo is not None:
            return value
        return value.replace(tzinfo=timezone.utc)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def database_url(path: Path) -> str:
    return f"sqlite:///{path}"


def make_engine(path: Path):
    engine = create_engine(
        database_url(path),
        connect_args={"check_same_thread": False, "timeout": 10},
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    return engine


def alembic_config(path: Path) -> Config:
    config = Config(str(PROJECT_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url(path).replace("%", "%%"))
    return config


def upgrade_database(path: Path) -> Path | None:
    """Apply pending migrations. Returns the backup of the old file, if any.

    An existing database is upgraded as a copy that replaces the original only
    after every step succeeded. SQLite cannot reliably roll back schema
    changes, so a failure halfway must never touch the real file.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or path.stat().st_size == 0:
        command.upgrade(alembic_config(path), "head")
        return None

    head = ScriptDirectory.from_config(alembic_config(path)).get_current_head()
    engine = create_engine(database_url(path))
    with engine.connect() as connection:
        current = MigrationContext.configure(connection).get_current_revision()
    engine.dispose()
    if current == head:
        return None

    working_copy = path.with_name(f"{path.stem}.upgrading.db")
    shutil.copy2(path, working_copy)
    try:
        command.upgrade(alembic_config(working_copy), "head")
    except Exception:
        working_copy.unlink(missing_ok=True)
        raise
    stamp = utc_now().strftime("%Y%m%dT%H%M%S%f")
    backup = path.with_name(f"{path.stem}.backup-{stamp}.db")
    shutil.copy2(path, backup)
    os.replace(working_copy, path)
    return backup
