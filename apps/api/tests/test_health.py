from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ordinal_api.config import Settings
from ordinal_api.main import create_app


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    database_path = tmp_path / "test.db"
    app = create_app(Settings(database_url=f"sqlite:///{database_path}"))

    with TestClient(app) as test_client:
        yield test_client


def test_health_reports_api_and_database_status(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "database": "connected"}
