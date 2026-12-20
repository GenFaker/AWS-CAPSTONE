"""Production settings fail closed; AI keys stay on the server."""
import json

import httpx
import pytest

import app as app_module
from conftest import ADMIN, CUSTOMER, log_in, make_client, sign_up
from services.config import Settings, load_dotenv
from services.llm_client import enrich_report
from services.storage import PersistentWorkspace


@pytest.fixture()
def production(monkeypatch, tmp_path):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://ballan.example")
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused/db")
    import services.postgres_storage
    monkeypatch.setattr(services.postgres_storage, "PostgresWorkspace", lambda url: PersistentWorkspace(tmp_path / "online"))


def test_production_requires_https_origin_and_postgres(monkeypatch):
    monkeypatch.setenv("VERCEL", "1")
    with pytest.raises(RuntimeError, match="HTTPS"):
        Settings.from_environment()
    monkeypatch.setenv("PUBLIC_ORIGIN", "https://ballan.example")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        Settings.from_environment()
    monkeypatch.setenv("DATABASE_URL", "mysql://nope")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        Settings.from_environment()


@pytest.mark.parametrize("origin", ["http://ballan.example", "https://ballan.example/path", "https://user:pass@ballan.example", "https://ballan.example?x=1"])
def test_origin_must_be_exact(production, monkeypatch, origin):
    monkeypatch.setenv("PUBLIC_ORIGIN", origin)
    with pytest.raises(RuntimeError):
        Settings.from_environment()


def test_short_admin_password_is_refused(monkeypatch):
    monkeypatch.setenv("ADMIN_EMAIL", "a@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "short")
    with pytest.raises(RuntimeError, match="12 characters"):
        Settings.from_environment()


def test_production_uses_secure_host_cookie_and_exact_host(production):
    application = app_module.create_app()
    with make_client(application) as wrong_host:
        assert wrong_host.get("/").status_code == 403
    from fastapi.testclient import TestClient
    with TestClient(application, base_url="https://ballan.example", headers={"X-Requested-With": "fetch"}) as online:
        response = online.post("/api/auth/signup", json=CUSTOMER)
        assert response.status_code == 201
        cookie = response.headers["set-cookie"]
        assert cookie.startswith("__Host-session=") and "Secure" in cookie and "HttpOnly" in cookie
        assert online.post("/api/folders", json={"name": "x"}, headers={"Origin": "https://evil.example"}).status_code == 403
        assert "postgresql://unused" not in response.text


def test_dotenv_does_not_override_real_environment(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text('# comment\nAI_MODEL="from-file"\nexport GROQ_API_KEY=file-key\nBROKEN LINE\n', encoding="utf-8")
    monkeypatch.setenv("AI_MODEL", "from-environment")
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    load_dotenv(env_file)
    import os
    assert os.environ["AI_MODEL"] == "from-environment"
    assert os.environ["GROQ_API_KEY"] == "file-key"


def test_unknown_ai_provider_is_refused(monkeypatch):
    monkeypatch.setenv("AI_PROVIDER", "openai")
    with pytest.raises(RuntimeError, match="AI_PROVIDER"):
        Settings.from_environment()


@pytest.mark.parametrize("status", [200, 401])
def test_server_side_ai_key_is_used_but_never_exposed(monkeypatch, tmp_path, status):
    monkeypatch.setenv("AI_PROVIDER", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "private-test-key")

    async def injected(result, settings):
        assert settings.api_key == "private-test-key"
        explanations = {s.service_id: "Review the supplied access and encryption controls before deploying this AWS service." for s in result.recommendations}
        payload = {"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps({"explanations": explanations})}]}
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(status, json=payload))) as transport:
            return await enrich_report(result, settings, transport)

    monkeypatch.setattr(app_module, "enrich_report", injected)
    application = app_module.create_app(tmp_path / "data")
    application.state.accounts.create_user(ADMIN["email"], ADMIN["name"], ADMIN["password"], role="admin")
    with make_client(application) as admin:
        log_in(admin, ADMIN)
        admin.post("/api/admin-unlock", json={"password": ADMIN["password"]})
        overview = admin.get("/api/admin/overview").json()
        assert overview["ai"]["provider"] == "claude" and "private-test-key" not in json.dumps(overview)
        check = admin.post("/api/admin/ai-test").json()
        assert check["ok"] is (status == 200)
    with make_client(application) as customer:
        sign_up(customer)
        folder = customer.post("/api/folders", json={"name": "AI"}).json()
        item = customer.post("/api/assessments", json={"title": "Test", "folder_id": folder["id"], "scope": {"mode": "full"}}).json()
        answers = {q["id"]: "yes" for q in customer.get("/api/knowledge").json()["questions"]}
        item = customer.put(f"/api/assessments/{item['id']}", json={"title": "Test", "answers": answers, "revision": item["revision"]}).json()
        response = customer.post("/api/evaluate", json={"title": "Test", "answers": answers, "scope": item["scope"],
                                                        "assessment_id": item["id"], "revision": item["revision"]})
        assert response.status_code == 200
        saved = customer.get(f"/api/reports/{response.json()['handle']}").json()["report"]
        assert saved["provider_used"] == ("claude" if status == 200 else "mock")
        assert "private-test-key" not in json.dumps(saved)


def test_missing_ai_key_falls_back_to_offline(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_PROVIDER", "groq")
    application = app_module.create_app(tmp_path / "data")
    application.state.accounts.create_user(ADMIN["email"], ADMIN["name"], ADMIN["password"], role="admin")
    with make_client(application) as admin:
        log_in(admin, ADMIN)
        admin.post("/api/admin-unlock", json={"password": ADMIN["password"]})
        ai = admin.get("/api/admin/overview").json()["ai"]
        assert ai["provider"] == "mock" and ai["missing_key"] is True


def test_vercel_production_domain_fills_in_a_missing_public_origin(monkeypatch, tmp_path):
    from services.config import Settings
    for name in ("PUBLIC_ORIGIN", "APP_ENV", "ADMIN_EMAIL", "ADMIN_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("DATABASE_URL", "postgresql://user:pw@db.example.com:6543/postgres")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "aws-capstone.vercel.app")
    assert Settings.from_environment(tmp_path).public_origin == "https://aws-capstone.vercel.app"
    monkeypatch.setenv("PUBLIC_ORIGIN", " aws-capstone.vercel.app/ ")
    assert Settings.from_environment(tmp_path).public_origin == "https://aws-capstone.vercel.app"
    monkeypatch.setenv("PUBLIC_ORIGIN", '"https://aws-capstone.vercel.app"')
    assert Settings.from_environment(tmp_path).public_origin == "https://aws-capstone.vercel.app"
