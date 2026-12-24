import sqlite3

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext

import app.db as db
from app.db import Base, make_engine, upgrade_database

# The schema of databases made by the first prototype, before migrations.
PROTOTYPE = """
CREATE TABLE vendors (id INTEGER NOT NULL PRIMARY KEY, vendor_code VARCHAR NOT NULL UNIQUE,
  name VARCHAR NOT NULL, normalized_name VARCHAR NOT NULL, aliases JSON NOT NULL);
CREATE TABLE purchase_orders (id INTEGER NOT NULL PRIMARY KEY,
  vendor_id INTEGER NOT NULL REFERENCES vendors (id), po_number VARCHAR NOT NULL UNIQUE,
  currency VARCHAR NOT NULL, total_cents INTEGER NOT NULL);
CREATE TABLE purchase_order_lines (id INTEGER NOT NULL PRIMARY KEY,
  purchase_order_id INTEGER NOT NULL REFERENCES purchase_orders (id), item_code VARCHAR NOT NULL,
  description VARCHAR NOT NULL, quantity INTEGER NOT NULL, unit_price_cents INTEGER NOT NULL,
  line_total_cents INTEGER NOT NULL,
  CONSTRAINT uq_po_item_code UNIQUE (purchase_order_id, item_code));
CREATE TABLE invoice_processing_results (id INTEGER NOT NULL PRIMARY KEY,
  invoice_number VARCHAR NOT NULL, vendor_id INTEGER REFERENCES vendors (id),
  purchase_order_id INTEGER REFERENCES purchase_orders (id), status VARCHAR NOT NULL,
  issues JSON NOT NULL, created_at DATETIME NOT NULL);
CREATE TABLE invoice_sources (id INTEGER NOT NULL PRIMARY KEY, source_type VARCHAR NOT NULL,
  source_reference VARCHAR NOT NULL, content_hash VARCHAR NOT NULL UNIQUE,
  invoice_number VARCHAR, status VARCHAR NOT NULL,
  processing_result_id INTEGER REFERENCES invoice_processing_results (id),
  created_at DATETIME NOT NULL, updated_at DATETIME NOT NULL);
INSERT INTO vendors VALUES (1, 'V1', 'Northstar, LLC', 'northstar, llc', '[]');
INSERT INTO purchase_orders VALUES (1, 1, 'PO-1', 'USD', 1999), (2, 1, 'PO1', 'USD', 5);
INSERT INTO purchase_order_lines VALUES (1, 1, 'A', 'Thing', 1, 1999, 1999);
INSERT INTO invoice_processing_results VALUES (1, 'X', 1, 1, 'matched', '[]', '2025-01-01');
INSERT INTO invoice_sources VALUES (1, 'pdf', 'x.pdf', 'h', 'X', 'ingested', 1, '2025-01-01', '2025-01-01');
"""


@pytest.fixture
def prototype(tmp_path):
    path = tmp_path / "old.db"
    connection = sqlite3.connect(path)
    connection.executescript(PROTOTYPE)
    connection.close()
    return path


def query(path, sql):
    connection = sqlite3.connect(path)
    try:
        return connection.execute(sql).fetchall()
    finally:
        connection.close()


def test_prototype_data_survives(prototype):
    backup = upgrade_database(prototype)
    assert query(backup, "SELECT count(*) FROM purchase_orders") == [(2,)]
    assert query(prototype, "SELECT name, normalized_name FROM vendors") == [("Northstar, LLC", "northstar")]
    assert query(prototype, "SELECT quantity, unit_price FROM purchase_order_lines") == [("1", "19.99")]
    assert query(prototype, "SELECT status FROM purchase_orders") == [("open",), ("open",)]
    assert query(prototype, "SELECT count(*) FROM invoice_sources") == [(1,)]
    assert query(prototype, "PRAGMA foreign_key_check") == []
    query(prototype, "INSERT INTO invoice_processing_results VALUES (2, NULL, NULL, NULL, 's', '[]', 'd')")
    assert upgrade_database(prototype) is None  # nothing left to do


def test_a_failed_upgrade_leaves_the_database_alone(prototype, monkeypatch):
    before = prototype.read_bytes()

    def explode(config, _target):
        path = config.get_main_option("sqlalchemy.url").removeprefix("sqlite:///")
        sqlite3.connect(path).executescript("DROP TABLE invoice_sources")
        raise RuntimeError("disk full")

    monkeypatch.setattr(db.command, "upgrade", explode)
    with pytest.raises(RuntimeError):
        upgrade_database(prototype)
    assert prototype.read_bytes() == before
    assert [p.name for p in prototype.parent.iterdir()] == ["old.db"]


def test_migrations_match_the_models(tmp_path):
    path = tmp_path / "new.db"
    upgrade_database(path)
    legacy = {"invoice_processing_results", "invoice_sources"}
    with make_engine(path).connect() as connection:
        context = MigrationContext.configure(connection, opts={
            "include_object": lambda _o, name, kind, _r, _c: not (kind == "table" and name in legacy)})
        assert compare_metadata(context, Base.metadata) == []
