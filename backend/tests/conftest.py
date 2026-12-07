#CONFIGURATION TEST
import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture
def client():
    """Provides a FastAPI test client for endpoint and integration checks."""
    with TestClient(app) as test_client:
        yield test_client