import os
import tempfile

# Point the app at a throwaway SQLite database before importing it.
_tmp = tempfile.mkdtemp(prefix="opspilot-test-")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/test.db"
os.environ["JWT_SECRET"] = "test-secret-not-for-production"
# Nothing listens here: monitoring endpoints must report "unavailable"
# quickly and gracefully instead of hanging on DNS for "prometheus".
os.environ["PROMETHEUS_URL"] = "http://127.0.0.1:9"
# Same for OpenSearch, and never ship request logs during tests.
os.environ["OPENSEARCH_URL"] = "http://127.0.0.1:9"
os.environ["LOG_SHIPPING_ENABLED"] = "false"

import pytest
from fastapi.testclient import TestClient

from app.main import app


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client
