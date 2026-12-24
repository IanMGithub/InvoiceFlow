import shutil
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import PROJECT_DIR, Settings
from app.db import make_engine, upgrade_database
from app.main import create_app
from app.services.seed import seed_reference_data
from scripts.generate_test_pdfs import build_all
from tests.helpers import Api

FIXTURES = PROJECT_DIR / "fixtures"


@pytest.fixture(scope="session")
def pdfs() -> dict[str, bytes]:
    return build_all()


@pytest.fixture(scope="session")
def seeded_database(tmp_path_factory) -> Path:
    """Built once by the real migrations, then copied for each test."""
    path = tmp_path_factory.mktemp("template") / "template.db"
    settings = Settings(database_path=path)
    upgrade_database(path)
    engine = make_engine(path)
    with Session(engine) as session:
        seed_reference_data(session, settings, FIXTURES)
    engine.dispose()
    return path


@pytest.fixture
def settings(tmp_path, seeded_database) -> Settings:
    path = tmp_path / "test.db"
    shutil.copy(seeded_database, path)
    return Settings(database_path=path, upload_dir=tmp_path / "uploads")


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings), base_url="http://localhost") as test_client:
        yield test_client


@pytest.fixture
def api(client) -> Api:
    return Api(client)
