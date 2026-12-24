from alembic import context
from sqlalchemy import create_engine

import app.models  # noqa: F401  registers the tables on Base.metadata
from app.db import Base

LEGACY_TABLES = {"invoice_processing_results", "invoice_sources"}


def include_object(obj, name, type_, reflected, compare_to):
    return not (type_ == "table" and name in LEGACY_TABLES)


# Foreign keys stay off here: SQLite changes a table by rebuilding it, and
# enforcement would reject dropping the old copy while children point to it.
engine = create_engine(context.config.get_main_option("sqlalchemy.url"))
with engine.connect() as connection:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        include_object=include_object,
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()
engine.dispose()
