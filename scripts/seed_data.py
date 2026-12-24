"""Add the sample vendors and purchase orders: python -m scripts.seed_data"""

from sqlalchemy.orm import Session

from app.config import PROJECT_DIR, load_settings
from app.db import make_engine, upgrade_database
from app.services.seed import seed_reference_data


def main():
    settings = load_settings()
    backup = upgrade_database(settings.database_path)
    if backup:
        print(f"Database upgraded. The previous version is saved as {backup.name}")
    with Session(make_engine(settings.database_path)) as session:
        added = seed_reference_data(session, settings, PROJECT_DIR / "fixtures")
    print("Added: " + ", ".join(added) if added else "Sample data is already there.")


if __name__ == "__main__":
    main()
