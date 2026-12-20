"""Shared fixtures. Every test gets its own data folder and a clean configuration."""
import pytest
from fastapi.testclient import TestClient

from app import create_app

CONFIG_VARIABLES = ("APP_ENV", "VERCEL", "DATABASE_URL", "PUBLIC_ORIGIN", "ADMIN_EMAIL", "ADMIN_PASSWORD",
                    "AI_PROVIDER", "AI_MODEL", "ANTHROPIC_API_KEY", "GROQ_API_KEY", "AEGIS_WEB_DATA_DIR")
HEADERS = {"X-Requested-With": "fetch"}
CUSTOMER = {"name": "Casey Customer", "email": "casey@example.com", "password": "customer-pass-1"}
ADMIN = {"name": "Ada Admin", "email": "ada@example.com", "password": "admin-password-1"}


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    for key in CONFIG_VARIABLES:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AEGIS_DATA_DIR", str(tmp_path / "desktop-data"))
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "web-data"))


def make_client(app, **kwargs):
    return TestClient(app, base_url="http://127.0.0.1", headers=HEADERS, **kwargs)


def sign_up(client, account=CUSTOMER):
    response = client.post("/api/auth/signup", json=account)
    assert response.status_code == 201, response.text
    return response.json()["user"]


def log_in(client, account):
    response = client.post("/api/auth/login", json={"email": account["email"], "password": account["password"]})
    assert response.status_code == 200, response.text
    return response.json()["user"]


@pytest.fixture()
def application(tmp_path):
    return create_app(tmp_path / "app-data")


@pytest.fixture()
def client(application):
    """A signed-in customer."""
    with make_client(application) as active:
        sign_up(active)
        yield active


@pytest.fixture()
def admin_client(application):
    """A signed-in admin."""
    application.state.accounts.create_user(ADMIN["email"], ADMIN["name"], ADMIN["password"], role="admin")
    with make_client(application) as active:
        log_in(active, ADMIN)
        assert active.post("/api/admin-unlock", json={"password": ADMIN["password"]}).status_code == 200
        yield active
