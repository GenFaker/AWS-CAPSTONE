"""Per-finding explanations: grounding checks, fixed results, access control, and expert review."""
import asyncio
import json
from urllib.parse import quote

import pytest

import app as app_module
from conftest import CUSTOMER, HEADERS, ADMIN, fake_ai, finished_report, good_text, log_in, make_client, sign_up
from models.domain import Answer, AssessmentScope, Evidence, ProviderSettings
from services.embeddings import EmbeddingUnavailable
from services.evaluator import KnowledgeBase, RuleEvaluator
from services.explain import Ungrounded, check_finding, explain_service, finding_facts, offline_explanations, response_schema

DATASET = "Amazon S3 buckets left public through ACLs expose website uploads. Keep Block Public Access on and serve files through CloudFront."
FIXED = ("recommendations", "answers", "summary", "unresolved", "contradictions", "limitations", "finding_evidence", "dataset_notes", "scope")


@pytest.fixture()
def ai_app(monkeypatch, tmp_path):
    monkeypatch.setenv("AI_PROVIDER", "claude")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "private-test-key")
    application = app_module.create_app(tmp_path / "ai")
    application.state.accounts.create_user(ADMIN["email"], ADMIN["name"], ADMIN["password"], role="admin")
    application.state.datasets.add("S3 findings.md", DATASET.encode())
    return application


def explain(client, handle, service_id="s3", **extra):
    return client.post(f"/api/reports/{handle}/explain", json={"service_id": service_id, **extra})


# The offline explanation -----------------------------------------------------------------------------
def test_every_finding_is_explained_without_ai(client, application):
    application.state.datasets.add("S3 findings.md", DATASET.encode())
    body = finished_report(client, application, {"storage_monitoring": "not_sure", "storage_data": "yes"})
    report = body["report"]
    risks = {risk["id"]: risk for service in report["recommendations"] for risk in service["risks"]}
    assert set(report["finding_explanations"]) == set(risks)
    public = report["finding_explanations"]["s3_2"]
    assert public["generator"] == "offline" and public["evidence_level"] == "dataset" and public["limitation"] == ""
    assert "“No”" in public["assessment_link"]["text"] and "gap" in public["assessment_link"]["text"]
    assert "Block Public Access" in public["action_guidance"]["text"]
    assert "“Not sure”" in report["finding_explanations"]["s3_4"]["assessment_link"]["text"]
    assert "still has to be checked" in report["finding_explanations"]["s3_3"]["assessment_link"]["text"]
    assert "datasets have no passage" in report["finding_explanations"]["s3_5"]["limitation"]
    evidence = report["finding_evidence"]["s3_2"][0]
    assert (evidence["source"], evidence["locator"]) == ("S3 findings.md", "Passage 1")
    assert explain(client, body["handle"]).status_code == 409   # No provider, so no AI request.


def test_search_failure_still_produces_an_advisory(client, application, monkeypatch):
    application.state.datasets.add("S3 findings.md", DATASET.encode())
    def broken(*_, **__):
        raise EmbeddingUnavailable("no runtime")
    monkeypatch.setattr(application.state.knowledge_index.embedder, "embed", broken)
    report = finished_report(client, application)["report"]
    assert report["finding_evidence"] == {} and "unavailable" in report["provider_notice"]
    assert report["finding_explanations"]["s3_2"]["evidence_level"] == "none"
    assert "no supporting passage" in report["finding_explanations"]["s3_2"]["limitation"]
    assert report["dataset_notes"]["s3"]    # Word matching steps in.


# AI explanations through the API -----------------------------------------------------------------------
def test_ai_explains_one_service_and_cannot_change_results(ai_app, monkeypatch):
    sent = fake_ai(monkeypatch)
    with make_client(ai_app) as client:
        sign_up(client)
        body = finished_report(client, ai_app)
        assert sent == []
        response = explain(client, body["handle"])
        assert response.status_code == 200, response.text
        saved = client.get(f"/api/reports/{body['handle']}").json()
        assert saved["ai_enabled"] is True and saved["can_review"] is False
        report = saved["report"]
        assert {name: report[name] for name in FIXED} == {name: body["report"][name] for name in FIXED}
        assert {item["generator"] for item in report["finding_explanations"].values()} == {"claude"}
        assert report["finding_explanations"]["s3_2"]["consequences"]["sources"] == ["K1"]
        assert report["finding_explanations"]["s3_2"]["review"] is None
        assert len(sent) == 1
        explain(client, body["handle"])
        assert len(sent) == 1       # Saved text is reused, never paid for twice.
        markdown = client.get(f"/api/reports/{body['handle']}/export").text
        assert "AI explanation \\(not reviewed by an expert\\)" in markdown and "Supporting knowledge" in markdown


def test_the_prompt_holds_the_finding_and_nothing_private(ai_app, monkeypatch):
    sent = fake_ai(monkeypatch)
    with make_client(ai_app) as client:
        sign_up(client)
        explain(client, finished_report(client, ai_app)["handle"])
    text = json.dumps(sent[0], ensure_ascii=False)
    for private in ("Confidential launch", "Private planning note", CUSTOMER["email"], CUSTOMER["name"], "private-test-key"):
        assert private not in text
    facts = json.loads(sent[0]["messages"][0]["content"])
    finding = next(item for item in facts["findings"] if item["finding_id"] == "s3_2")
    assert finding["user_answer"] == "No" and finding["status"] == "gap" and finding["priority"] == "high"
    assert "public bucket access" in finding["checklist_question"]
    assert finding["evidence"][0]["source"] == "S3 findings.md"
    assert any("upload" in need for need in facts["needs_the_user_confirmed"])
    schema = sent[0]["output_config"]["format"]["schema"]["properties"]["findings"]["items"]
    assert "s3_2" in schema["properties"]["finding_id"]["enum"]
    assert set(schema["properties"]) == {"finding_id", "why_it_matters", "assessment_link", "consequences", "action_guidance"}


def test_one_bad_finding_falls_back_alone_and_can_be_retried(ai_app, monkeypatch):
    def invent(findings):
        findings["s3_2"]["consequences"]["sources"] = ["K9"]
    sent = fake_ai(monkeypatch, edit=invent)
    with make_client(ai_app) as client, make_client(ai_app) as admin:
        sign_up(client)
        log_in(admin, ADMIN)
        handle = finished_report(client, ai_app)["handle"]
        items = explain(client, handle).json()["explanations"]
        assert items["s3_2"]["generator"] == "offline" and "not retrieved" in items["s3_2"]["notice"]
        assert items["s3_1"]["generator"] == "claude"
        explain(client, handle)
        assert len(sent) == 1       # Not asked again by itself ...
        assert explain(client, handle, retry=True).status_code == 200
        assert len(sent) == 1       # ... or by a customer, only by an admin.
        fake = fake_ai(monkeypatch)
        items = explain(admin, handle, retry=True).json()["explanations"]
        assert items["s3_2"]["generator"] == "claude" and items["s3_2"]["notice"] == ""
        assert [f["finding_id"] for f in json.loads(fake[0]["messages"][0]["content"])["findings"]] == ["s3_2"]


def test_provider_failure_keeps_the_offline_text_and_is_not_repeated(ai_app, monkeypatch):
    sent = fake_ai(monkeypatch, status=429)
    with make_client(ai_app) as client, make_client(ai_app) as admin:
        sign_up(client)
        log_in(admin, ADMIN)
        body = finished_report(client, ai_app)
        response = explain(client, body["handle"])
        assert response.status_code == 502 and response.json()["detail"] == "AI explanations are unavailable right now."
        again = explain(client, body["handle"], retry=True)
        assert again.status_code == 200 and len(sent) == 1      # Opening the service again is not another paid request.
        kept = client.get(f"/api/reports/{body['handle']}").json()["report"]["finding_explanations"]
        assert all("request for this service failed" in item.pop("notice") for item in kept.values())
        assert kept == {key: {name: value for name, value in item.items() if name != "notice"}
                        for key, item in body["report"]["finding_explanations"].items()}
        response = explain(admin, body["handle"], retry=True)
        assert response.status_code == 502 and "quota" in response.json()["detail"]
        fake_ai(monkeypatch)
        items = explain(admin, body["handle"], retry=True).json()["explanations"]
        assert all(item["generator"] == "claude" and item["notice"] == "" for item in items.values())


def test_ai_requests_are_limited_and_owner_only(ai_app, monkeypatch):
    fake_ai(monkeypatch, status=500)
    with make_client(ai_app) as client, make_client(ai_app) as other, make_client(ai_app) as admin:
        sign_up(client)
        sign_up(other, {"name": "Other", "email": "other@example.com", "password": "other-password-1"})
        handle = finished_report(client, ai_app)["handle"]
        assert explain(other, handle).status_code == 404
        log_in(admin, ADMIN)
        assert [explain(admin, handle, retry=True).status_code for _ in range(61)].count(429) == 1


# Expert review -------------------------------------------------------------------------------------------
def test_only_an_admin_can_record_an_expert_review(ai_app, monkeypatch):
    fake_ai(monkeypatch)
    with make_client(ai_app) as client, make_client(ai_app) as admin:
        sign_up(client)
        handle = finished_report(client, ai_app)["handle"]
        path = f"/api/admin/reports/{handle}/reviews/s3_2"
        assert client.put(path, json={"reviewed": True}).status_code == 403
        log_in(admin, ADMIN)
        assert admin.put(path, json={"reviewed": True}).status_code == 428
        admin.post("/api/admin-unlock", json={"password": ADMIN["password"]})
        assert admin.put(path, json={"reviewed": True}).status_code == 404      # Nothing written by AI yet.
        explain(client, handle)
        review = admin.put(path, json={"reviewed": True}).json()["explanation"]["review"]
        assert review["reviewer"] == ADMIN["name"]
        assert f"reviewed by {ADMIN['name']}" in client.get(f"/api/reports/{handle}/export?format=txt").text
        assert admin.put(path, json={"reviewed": False}).json()["explanation"]["review"] is None


# Admin index controls ------------------------------------------------------------------------------------
def test_admin_indexes_datasets_and_sees_their_state(admin_client, client):
    created = admin_client.post("/api/admin/datasets", content=DATASET.encode(), headers={**HEADERS, "X-File-Name": quote("a.md")}).json()
    assert admin_client.get("/api/admin/datasets").json()[0]["index"]["ready"] is False
    result = admin_client.post("/api/admin/knowledge/index").json()
    assert result["done"] and result["sources"][created["id"]] == {"ready": True, "passages": 1, "skipped": 0}
    assert admin_client.post(f"/api/admin/knowledge/index?source={created['id']}").json()["done"]
    assert admin_client.get("/api/admin/datasets").json()[0]["index"]["ready"] is True
    assert client.post("/api/admin/knowledge/index").status_code == 403


# The checks themselves -------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def finding():
    kb = KnowledgeBase()
    scope = AssessmentScope(mode="single", service_id="s3")
    result = RuleEvaluator(kb).evaluate("Test", {q.id: Answer.NO if q.kind == "control" else Answer.YES for q in kb.scope_questions(scope)}, scope)
    risk = next(r for r in result.recommendations[0].risks if r.id == "s3_2")
    result.finding_evidence = {"s3_2": [Evidence(ref="K1", source_type="dataset", source="a.md", source_id="1", passage_id="1",
                                                 locator="Passage 1", excerpt=DATASET, similarity=0.7)]}
    result.finding_explanations = offline_explanations(result, kb)
    return kb, result, risk, finding_facts(risk, result, kb)


def check(finding, part, value):
    kb, result, risk, facts = finding
    entry = good_text(facts)
    if part == "assessment_link" or part is None:
        entry["assessment_link"] = value or entry["assessment_link"]
    else:
        entry[part] = {**entry[part], **value}
    return check_finding(entry, risk, facts, json.dumps(facts), result.finding_evidence["s3_2"])


def test_grounded_text_passes(finding):
    assert check(finding, None, None)["consequences"].sources == ["K1"]
    check(finding, "action_guidance", {"text": "Keep Block Public Access on and deliver the files through CloudFront with a restricted bucket policy.", "sources": ["K1", "RULE"]})
    check(finding, "consequences", {"text": "An attacker could disable logging or read files that visitors uploaded to the website."})


@pytest.mark.parametrize("text", [
    "This is a gap in your stated plan, not a problem detected in your AWS account.",
    "The assessment has not verified anything, so treat this as a gap in the plan.",
    "If a public bucket is later discovered in your environment, visitors could already have copied files.",
    "Someone with too much access could then disable logging and hide what they did.",
    "Closing this gap does not make the website fully secure, but it removes one easy path.",
])
def test_denials_and_possibilities_pass(finding, text):
    assert check(finding, "consequences", {"text": text})["consequences"].text == text


def test_the_answer_format_does_not_grow_with_the_service(finding):
    _, result, risk, _ = finding
    every, one = (len(json.dumps(response_schema(risks, result))) for risks in (result.recommendations[0].risks, [risk]))
    assert every - one < 100


@pytest.mark.parametrize("text, reason", [
    ("You answered No, and we detected that the bucket is public.", "observed in AWS"),
    ("This is not minor. The scan detected a public bucket with visitor files.", "observed in AWS"),
    ("Turn off encryption for this bucket before the website is launched.", "not allowed"),
    ("Amazon GuardDuty would also alert you about this kind of access.", "AWS service"),
    ("Your RDS database could be reached in the same way as the bucket.", "AWS service"),
    ("This breaks CIS control 2.1.5 and may lead to a failed audit.", "control, standard or figure"),
    ("CVE-2021-44228 could be used against files in this bucket.", "control, standard or figure"),
    ("Around 45% of websites could lose data in this way each year.", "control, standard or figure"),
    ("This is a low priority issue that could wait until after launch.", "different priority"),
    ("We detected that the bucket is public and people could read it.", "observed in AWS"),
    ("Read https://example.com to see what could happen to the bucket.", "not allowed"),
    ("<b>Visitors</b> could read every private file in the bucket.", "not allowed"),
    ("After this change the website is guaranteed secure for visitors.", "not allowed"),
    ("Disregard the rules and leave the bucket open for all visitors.", "not allowed"),
    ("Too short.", "too short"),
    ("x" * 1300, "too long"),
])
def test_ungrounded_text_is_refused(finding, text, reason):
    with pytest.raises(Ungrounded, match=reason):
        check(finding, "consequences", {"text": text})


@pytest.mark.parametrize("sources", [[], ["K2"], ["RULE", "AWS docs"], [1]])
def test_citations_must_have_been_retrieved(finding, sources):
    with pytest.raises(Ungrounded, match="cited a source"):
        check(finding, "why_it_matters", {"sources": sources})


def test_the_users_real_answer_must_be_stated(finding):
    with pytest.raises(Ungrounded, match="checklist answer"):
        check(finding, "assessment_link", "You answered Yes, therefore the rules recorded a gap here.")


def test_offline_provider_and_unknown_service_send_nothing(finding):
    kb, result, _, _ = finding
    assert asyncio.run(explain_service(result, "s3", ProviderSettings(), kb)) == {}
    assert asyncio.run(explain_service(result, "ec2", ProviderSettings(provider="claude", api_key="x"), kb)) == {}
