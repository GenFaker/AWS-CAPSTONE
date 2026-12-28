"""Shared fixtures. Every test gets its own data folder and a clean configuration."""
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app import create_app
from models.domain import AssessmentScope
from services import explain as explain_module
from services.llm_client import complete_json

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


# Assessments and a stand-in AI provider ------------------------------------------------------------
def finished_report(client, application, answers=None, service_id="s3"):
    """Create, answer and generate a single-service advisory. Controls default to No, needs to Yes."""
    folder = client.post("/api/folders", json={"name": "Plans"}).json()
    item = client.post("/api/assessments", json={"title": "Confidential launch", "folder_id": folder["id"],
                                                 "scope": {"mode": "single", "service_id": service_id}}).json()
    questions = application.state.knowledge_base.scope_questions(AssessmentScope.model_validate(item["scope"]))
    chosen = {q.id: (answers or {}).get(q.id, "no" if q.kind == "control" else "yes") for q in questions}
    item = client.put(f"/api/assessments/{item['id']}", json={
        "title": item["title"], "answers": chosen, "notes": "Private planning note", "plan_status": "in_progress",
        "revision": item["revision"], "selected_category": None}).json()
    response = client.post("/api/evaluate", json={"assessment_id": item["id"], "revision": item["revision"],
                                                  "title": item["title"], "scope": item["scope"], "answers": chosen})
    assert response.status_code == 200, response.text
    return response.json()


def good_text(finding):
    """AI text that passes every check for a finding, given exactly what the AI was sent about it."""
    refs = [item["ref"] for item in finding["evidence"]]
    return {
        "why_it_matters": {"text": f"This finding matters because of the following risk. {finding['risk_description']}", "sources": ["RULE"]},
        "assessment_link": f"You answered {finding['user_answer']} to the checklist question, so the rules recorded this finding.",
        "consequences": {"text": "If this stays unresolved, website data could be reached by people who should not see it.", "sources": refs[:1] or ["RULE"]},
        "action_guidance": {"text": f"Work through the recommended action before launch. {finding['recommended_action']}", "sources": ["RULE"]},
    }


def fake_ai(monkeypatch, status=200, edit=None):
    """Answer Claude requests in-process. Returns the list of request bodies that were sent."""
    sent = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        findings = {f["finding_id"]: good_text(f) for f in json.loads(body["messages"][0]["content"])["findings"]}
        if edit:
            edit(findings)
        listed = [{"finding_id": key, **value} if isinstance(value, dict) else value for key, value in findings.items()]
        return httpx.Response(status, json={"stop_reason": "end_turn", "content": [{"type": "text", "text": json.dumps({"findings": listed})}]})

    async def injected(settings, system, user, schema, client=None):
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as transport:
            return await complete_json(settings, system, user, schema, transport)

    monkeypatch.setattr(explain_module, "complete_json", injected)
    return sent
