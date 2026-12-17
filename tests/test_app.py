"""Request guards, page protection, advisory generation, and exports.

All tests run in-process in offline mode. No AWS account, AI provider, or secrets are needed.
"""
from __future__ import annotations

import pytest

from app import MAX_BODY_BYTES
from conftest import ADMIN, make_client, sign_up
from models.domain import Answer, AssessmentScope
from services.evaluator import RuleEvaluator


def assert_hardened(response):
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"
    policy = response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in policy and "default-src 'self'" in policy and "unsafe-inline" not in policy


def saved_assessment(client, application, answers=None, title="SME website assessment", scope=None):
    """Create a folder and an assessment, then save complete answers for it."""
    scope = scope or {"mode": "full"}
    folder = client.post("/api/folders", json={"name": "Plans"}).json()
    item = client.post("/api/assessments", json={"title": title, "folder_id": folder["id"], "scope": scope}).json()
    kb = application.state.knowledge_base
    if answers is None:
        answers = {q.id: ("no" if q.kind == "requirement" else "not_applicable") for q in kb.scope_questions(AssessmentScope.model_validate(item["scope"]))}
        if "storage_files" in answers:
            answers["storage_files"] = "yes"
            for q in kb.questions:
                if q.category in {"storage", "security"} and q.kind == "control" and q.id in answers:
                    answers[q.id] = "yes"
    saved = client.put(f"/api/assessments/{item['id']}", json={"title": item["title"], "answers": answers, "revision": item["revision"]})
    assert saved.status_code == 200, saved.text
    return saved.json()


def generate(client, item):
    return client.post("/api/evaluate", json={"assessment_id": item["id"], "revision": item["revision"],
                                              "title": item["title"], "scope": item["scope"], "answers": item["answers"]})


def test_public_pages_are_served_hardened(application):
    with make_client(application) as anonymous:
        for path in ("/", "/login", "/signup"):
            response = anonymous.get(path)
            assert response.status_code == 200
            assert_hardened(response)
        assert anonymous.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("path", ["/app", "/account", "/admin"])
def test_private_pages_redirect_visitors_to_login(application, path):
    with make_client(application, follow_redirects=False) as anonymous:
        response = anonymous.get(path)
        assert response.status_code == 303
        assert response.headers["location"] == f"/login?next={path}"


def test_admin_page_is_forbidden_to_customers_and_open_to_admins(client, admin_client):
    customer_page = client.get("/admin")
    assert customer_page.status_code == 403
    assert "administrators only" in customer_page.text
    assert admin_client.get("/admin").status_code == 200


def test_signed_in_visitors_skip_login_pages(client):
    response = client.get("/login", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/app"


def test_api_requires_a_session(application):
    with make_client(application) as anonymous:
        for path in ("/api/knowledge", "/api/workspace", "/api/me"):
            response = anonymous.get(path)
            assert response.status_code == 401
            assert_hardened(response)


def test_writes_require_the_fetch_header(client):
    response = client.post("/api/folders", json={"name": "No header"}, headers={"X-Requested-With": ""})
    assert response.status_code == 403
    assert client.get("/api/workspace").json()["folders"] == []


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.evil.example", "localhost.evil.example", "testserver"])
def test_dns_rebinding_hosts_are_rejected(client, host):
    response = client.get("/api/knowledge", headers={"host": host})
    assert response.status_code == 403
    assert "local application hosts" in response.json()["detail"]
    assert_hardened(response)


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1:8765", "http://localhost"])
def test_cross_origin_requests_are_rejected(client, origin):
    response = client.post("/api/folders", json={"name": "Bad"}, headers={"origin": origin})
    assert response.status_code == 403
    assert "Cross-origin" in response.json()["detail"]


def test_knowledge_matrix_is_complete(client):
    knowledge = client.get("/api/knowledge", headers={"origin": "http://127.0.0.1"}).json()
    assert len(knowledge["categories"]) == 5
    assert knowledge["service_count"] == 11
    assert len(knowledge["dimensions"]) == 5
    assert len([q for q in knowledge["questions"] if q["kind"] == "control"]) == 25
    assert "expert validation required" in knowledge["review_status"].lower()


def test_advisory_comes_from_the_rule_engine(client, application):
    item = saved_assessment(client, application)
    response = generate(client, item)
    assert response.status_code == 200, response.text
    result = response.json()
    expected = RuleEvaluator(application.state.knowledge_base).evaluate(item["title"], {k: Answer(v) for k, v in item["answers"].items()})
    assert result["report"]["recommendations"] == [r.model_dump(mode="json") for r in expected.recommendations]
    assert result["report"]["provider_used"] == "mock"
    assert result["handle"] != result["report"]["id"]
    assert result["assessment"]["report_count"] == 1
    assert_hardened(response)


def test_incomplete_checklist_cannot_generate(client, application):
    item = saved_assessment(client, application, answers={"storage_files": "yes"})
    response = generate(client, item)
    assert response.status_code == 422
    assert "Missing responses" in response.json()["detail"]


def test_client_cannot_send_ai_settings_or_prebuilt_findings(client, application):
    item = saved_assessment(client, application)
    payload = {"assessment_id": item["id"], "revision": item["revision"], "title": item["title"], "scope": item["scope"], "answers": item["answers"]}
    for extra in ({"settings": {"provider": "claude", "api_key": "secret-key-value"}}, {"report": {"recommendations": [{"service_id": "attacker"}]}}):
        response = client.post("/api/evaluate", json={**payload, **extra})
        assert response.status_code == 422
        assert "secret-key-value" not in response.text and "attacker" not in response.text


def test_oversized_body_is_rejected(client):
    response = client.post("/api/evaluate", content=b"x" * (MAX_BODY_BYTES + 1), headers={"content-type": "application/json"})
    assert response.status_code == 413
    assert_hardened(response)


@pytest.mark.parametrize("format,media_type", [("md", "text/markdown"), ("txt", "text/plain")])
def test_exports_use_the_saved_snapshot(client, application, format, media_type):
    item = saved_assessment(client, application)
    handle = generate(client, item).json()["handle"]
    response = client.get(f"/api/reports/{handle}/export", params={"format": format, "title": "Attacker replacement"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(media_type)
    assert response.headers["content-disposition"].startswith('attachment; filename="aws-advisory-')
    assert "Amazon S3" in response.text and "https://docs.aws.amazon.com/" in response.text
    assert "Attacker replacement" not in response.text


def test_unknown_report_and_bad_format(client, application):
    item = saved_assessment(client, application)
    result = generate(client, item).json()
    assert client.get(f"/api/reports/{result['report']['id']}/export").status_code == 404
    assert client.get("/api/reports/unknown-handle").status_code == 404
    assert client.get(f"/api/reports/{result['handle']}/export?format=pdf").status_code == 400
    report = client.get(f"/api/reports/{result['handle']}").json()
    assert report["assessment_id"] == item["id"]


def test_report_filename_is_sanitized(client, application):
    item = saved_assessment(client, application, title="../../unsafe X-Fake-Header: yes / project")
    handle = generate(client, item).json()["handle"]
    disposition = client.get(f"/api/reports/{handle}/export").headers["content-disposition"]
    assert "../" not in disposition and "\r" not in disposition and "\n" not in disposition


def test_api_schema_and_documentation_are_not_public(application):
    with make_client(application) as anonymous:
        for route in ("/docs", "/redoc", "/openapi.json"):
            assert anonymous.get(route).status_code == 404
