"""Sign up, login, sessions, profiles, customer isolation, and admin-only access."""
from __future__ import annotations

import json
import sqlite3

import pytest

from app import create_app
from conftest import ADMIN, CUSTOMER, log_in, make_client, sign_up

OTHER = {"name": "Olive Other", "email": "olive@example.com", "password": "other-pass-123"}


def cookie_name(client):
    return next(iter(client.cookies.keys()))


# Sign up and login ---------------------------------------------------------------
def test_signup_creates_a_customer_with_a_secure_session(application):
    with make_client(application) as visitor:
        response = visitor.post("/api/auth/signup", json={**CUSTOMER, "email": "  Casey@Example.COM "})
        assert response.status_code == 201
        user = response.json()["user"]
        assert user["email"] == "casey@example.com" and user["role"] == "customer"
        assert "password" not in json.dumps(user)
        set_cookie = response.headers["set-cookie"].lower()
        assert "httponly" in set_cookie and "samesite=lax" in set_cookie
        assert visitor.get("/api/me").json()["user"]["id"] == user["id"]


def test_signup_cannot_choose_its_own_role(application):
    with make_client(application) as visitor:
        assert visitor.post("/api/auth/signup", json={**CUSTOMER, "role": "admin"}).status_code == 422
        assert application.state.accounts.list_users() == []


def test_duplicate_email_and_weak_password_are_rejected(client, application):
    with make_client(application) as visitor:
        duplicate = visitor.post("/api/auth/signup", json={**CUSTOMER, "email": CUSTOMER["email"].upper()})
        assert duplicate.status_code == 409
        weak = visitor.post("/api/auth/signup", json={**OTHER, "password": "short"})
        assert weak.status_code == 422
        assert "short" not in weak.text


def test_passwords_and_session_tokens_are_stored_hashed(client, application):
    database = application.state.workspace.database_path
    with sqlite3.connect(database) as connection:
        stored_hash = connection.execute("SELECT password_hash FROM users").fetchone()[0]
        token_hashes = [row[0] for row in connection.execute("SELECT token_hash FROM sessions")]
    assert stored_hash.startswith("scrypt$") and CUSTOMER["password"] not in stored_hash
    token = client.cookies[cookie_name(client)]
    assert token not in token_hashes and len(token_hashes) == 1


def test_wrong_password_and_unknown_email_get_the_same_answer(client, application):
    with make_client(application) as visitor:
        wrong = visitor.post("/api/auth/login", json={"email": CUSTOMER["email"], "password": "wrong-password"})
        unknown = visitor.post("/api/auth/login", json={"email": "nobody@example.com", "password": "wrong-password"})
        assert wrong.status_code == unknown.status_code == 401
        assert wrong.json() == unknown.json()


def test_repeated_failed_logins_are_throttled(client, application):
    with make_client(application) as visitor:
        attempt = {"email": CUSTOMER["email"], "password": "wrong-password"}
        codes = [visitor.post("/api/auth/login", json=attempt).status_code for _ in range(9)]
        assert codes[:8] == [401] * 8 and codes[8] == 429
        correct = visitor.post("/api/auth/login", json={"email": CUSTOMER["email"], "password": CUSTOMER["password"]})
        assert correct.status_code == 429


def test_logout_ends_the_session_on_the_server(client, application):
    token = client.cookies["session"]
    with make_client(application) as replay:
        replay.cookies.set("session", token)
        assert replay.get("/api/me").status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/me").status_code == 401
        assert replay.get("/api/me").status_code == 401  # The stolen token no longer works.


# Profile -------------------------------------------------------------------------
def test_customer_can_update_profile(client):
    password = CUSTOMER["password"]
    response = client.patch("/api/me", json={"name": "Casey C.", "email": "casey.c@example.com", "current_password": password})
    assert response.status_code == 200
    assert client.get("/api/me").json()["user"]["email"] == "casey.c@example.com"
    assert client.patch("/api/me", json={"name": "Casey", "email": "not-an-email", "current_password": password}).status_code == 422


def test_profile_change_asks_for_the_current_password(client):
    assert client.patch("/api/me", json={"name": "Mallory", "email": "mallory@example.com"}).status_code == 422
    wrong = client.patch("/api/me", json={"name": "Mallory", "email": "mallory@example.com", "current_password": "wrong-password"})
    assert wrong.status_code == 400
    assert client.get("/api/me").json()["user"]["email"] == CUSTOMER["email"]


def test_profile_email_must_stay_unique(client, application):
    with make_client(application) as other:
        sign_up(other, OTHER)
    assert client.patch("/api/me", json={"name": "Casey", "email": OTHER["email"], "current_password": CUSTOMER["password"]}).status_code == 409


def test_password_change_checks_current_password_and_logs_out_other_devices(client, application):
    with make_client(application) as second_device:
        log_in(second_device, CUSTOMER)
        bad = client.post("/api/me/password", json={"current_password": "wrong", "new_password": "brand-new-pass"})
        assert bad.status_code == 400
        good = client.post("/api/me/password", json={"current_password": CUSTOMER["password"], "new_password": "brand-new-pass"})
        assert good.status_code == 200
        assert client.get("/api/me").status_code == 200
        assert second_device.get("/api/me").status_code == 401
    with make_client(application) as fresh:
        log_in(fresh, {**CUSTOMER, "password": "brand-new-pass"})


# Customer isolation ----------------------------------------------------------------
def test_customers_only_see_and_change_their_own_records(client, application):
    folder = client.post("/api/folders", json={"name": "Private"}).json()
    item = client.post("/api/assessments", json={"title": "Mine", "folder_id": folder["id"], "scope": {"mode": "single", "service_id": "s3"}}).json()
    from models.domain import AssessmentScope
    answers = {q.id: "yes" for q in application.state.knowledge_base.scope_questions(AssessmentScope.model_validate(item["scope"]))}
    item = client.put(f"/api/assessments/{item['id']}", json={"title": "Mine", "answers": answers, "revision": item["revision"]}).json()
    report = client.post("/api/evaluate", json={"assessment_id": item["id"], "revision": item["revision"], "title": "Mine",
                                                "scope": item["scope"], "answers": item["answers"]})
    assert report.status_code == 200, report.text
    handle = report.json()["handle"]

    with make_client(application) as other:
        sign_up(other, OTHER)
        assert other.get("/api/workspace").json() == {"folders": [], "assessments": []}
        assert other.get(f"/api/assessments/{item['id']}").status_code == 404
        assert other.put(f"/api/assessments/{item['id']}", json={"title": "Taken", "revision": item["revision"]}).status_code == 404
        assert other.delete(f"/api/assessments/{item['id']}?revision={item['revision']}").status_code == 404
        assert other.patch(f"/api/folders/{folder['id']}", json={"name": "Taken", "revision": 1}).status_code == 404
        assert other.request("DELETE", f"/api/folders/{folder['id']}", json={"revision": 1}).status_code == 404
        assert other.get(f"/api/reports/{handle}").status_code == 404
        assert other.get(f"/api/reports/{handle}/export").status_code == 404
        assert other.post("/api/assessments", json={"title": "Into yours", "folder_id": folder["id"], "scope": {"mode": "full"}}).status_code == 404
        own = other.post("/api/folders", json={"name": "Olive's"}).json()
        assert other.patch(f"/api/assessments/{item['id']}/folder", json={"folder_id": own["id"], "revision": item["revision"]}).status_code == 404
        assert other.post("/api/evaluate", json={"assessment_id": item["id"], "revision": item["revision"], "title": "Mine",
                                                 "scope": item["scope"], "answers": item["answers"]}).status_code == 404
    assert client.get(f"/api/assessments/{item['id']}").json()["title"] == "Mine"


# Admin access ------------------------------------------------------------------------
ADMIN_ROUTES = [("GET", "/api/admin/overview"), ("POST", "/api/admin/ai-test"), ("GET", "/api/admin/users"),
                ("POST", "/api/admin/users"), ("PATCH", "/api/admin/users/x"), ("DELETE", "/api/admin/users/x"),
                ("GET", "/api/admin/folders"), ("POST", "/api/admin/folders"), ("PATCH", "/api/admin/folders/x"),
                ("DELETE", "/api/admin/folders/x"), ("GET", "/api/admin/assessments"), ("POST", "/api/admin/assessments"),
                ("PATCH", "/api/admin/assessments/x"), ("DELETE", "/api/admin/assessments/x"), ("GET", "/api/admin/reports"),
                ("DELETE", "/api/admin/reports/x")]


@pytest.mark.parametrize("method,path", ADMIN_ROUTES)
def test_admin_api_blocks_visitors_and_customers(client, application, method, path):
    assert client.request(method, path, json={}).status_code == 403
    with make_client(application) as anonymous:
        assert anonymous.request(method, path, json={}).status_code == 401


def test_admin_manages_users(admin_client, client, application):
    customer = next(u for u in admin_client.get("/api/admin/users").json() if u["email"] == CUSTOMER["email"])
    created = admin_client.post("/api/admin/users", json={**OTHER, "role": "admin"})
    assert created.status_code == 201 and created.json()["role"] == "admin"
    assert admin_client.post("/api/admin/users", json=OTHER).status_code == 409

    promoted = admin_client.patch(f"/api/admin/users/{customer['id']}", json={"role": "admin", "name": "Casey Promoted"})
    assert promoted.status_code == 200 and promoted.json()["role"] == "admin"
    assert client.get("/api/admin/overview").status_code == 428  # Role applies on the next request, behind the password check.
    assert client.post("/api/admin-unlock", json={"password": CUSTOMER["password"]}).status_code == 200
    assert client.get("/api/admin/overview").status_code == 200
    admin_client.patch(f"/api/admin/users/{customer['id']}", json={"role": "customer"})
    assert client.get("/api/admin/overview").status_code == 403

    reset = admin_client.patch(f"/api/admin/users/{customer['id']}", json={"password": "reset-by-admin-1"})
    assert reset.status_code == 200
    assert client.get("/api/me").status_code == 401  # A reset logs the user out.
    with make_client(application) as fresh:
        log_in(fresh, {**CUSTOMER, "password": "reset-by-admin-1"})


def test_admin_cannot_delete_self_or_remove_the_last_admin(admin_client):
    me = admin_client.get("/api/me").json()["user"]
    assert admin_client.delete(f"/api/admin/users/{me['id']}").status_code == 409
    demote = admin_client.patch(f"/api/admin/users/{me['id']}", json={"role": "customer"})
    assert demote.status_code == 409 and "at least one admin" in demote.json()["detail"]


def test_admin_dashboard_asks_for_the_password_again(application):
    application.state.accounts.create_user(ADMIN["email"], ADMIN["name"], ADMIN["password"], role="admin")
    with make_client(application) as active:
        log_in(active, ADMIN)
        assert active.get("/api/admin/overview").status_code == 428
        assert active.post("/api/admin-unlock", json={"password": "wrong-password"}).status_code == 400
        assert active.get("/api/admin/users").status_code == 428
        assert active.post("/api/admin-unlock", json={"password": ADMIN["password"]}).status_code == 200
        assert active.get("/api/admin/overview").status_code == 200
        with make_client(application) as second_device:  # Unlocking is per session, not per account.
            log_in(second_device, ADMIN)
            assert second_device.get("/api/admin/overview").status_code == 428


def test_admin_unlock_expires_after_idle_time(admin_client, application, monkeypatch):
    import services.accounts as module
    from datetime import datetime as real, timedelta, timezone
    later = real.now(timezone.utc) + timedelta(minutes=module.ADMIN_UNLOCK_MINUTES + 1)

    class Later(real):
        @classmethod
        def now(cls, tz=None):
            return later

    monkeypatch.setattr(module, "datetime", Later)
    assert admin_client.get("/api/admin/overview").status_code == 428


def test_customers_cannot_unlock_the_admin_dashboard(client):
    assert client.post("/api/admin-unlock", json={"password": CUSTOMER["password"]}).status_code == 403


def test_deleting_a_user_removes_their_records(admin_client, client):
    folder = client.post("/api/folders", json={"name": "Doomed"}).json()
    client.post("/api/assessments", json={"title": "Doomed", "folder_id": folder["id"], "scope": {"mode": "full"}})
    customer = next(u for u in admin_client.get("/api/admin/users").json() if u["email"] == CUSTOMER["email"])
    assert customer["folder_count"] == 1 and customer["assessment_count"] == 1
    assert admin_client.delete(f"/api/admin/users/{customer['id']}").status_code == 200
    assert admin_client.get("/api/admin/folders").json() == []
    assert admin_client.get("/api/admin/assessments").json() == []
    assert client.get("/api/me").status_code == 401


def test_admin_manages_folders_assessments_and_reports(admin_client, client, application):
    customer = next(u for u in admin_client.get("/api/admin/users").json() if u["email"] == CUSTOMER["email"])
    folder = admin_client.post("/api/admin/folders", json={"name": "Assigned", "owner_id": customer["id"]})
    assert folder.status_code == 201
    folder = folder.json()
    assert client.get("/api/workspace").json()["folders"][0]["id"] == folder["id"]

    renamed = admin_client.patch(f"/api/admin/folders/{folder['id']}", json={"name": "Renamed"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "Renamed"

    item = admin_client.post("/api/admin/assessments", json={"title": "Admin made", "folder_id": folder["id"],
                                                             "scope": {"mode": "single", "service_id": "s3"}})
    assert item.status_code == 201
    item = item.json()
    assert admin_client.post("/api/admin/assessments", json={"title": "Bad", "folder_id": folder["id"],
                                                             "scope": {"mode": "single", "service_id": "nope"}}).status_code == 422
    updated = admin_client.patch(f"/api/admin/assessments/{item['id']}", json={"title": "Edited", "plan_status": "ready", "notes": "Checked"})
    assert updated.status_code == 200
    assert (updated.json()["title"], updated.json()["plan_status"], updated.json()["notes"]) == ("Edited", "ready", "Checked")

    second = admin_client.post("/api/admin/folders", json={"name": "Second", "owner_id": customer["id"]}).json()
    moved = admin_client.patch(f"/api/admin/assessments/{item['id']}", json={"folder_id": second["id"]})
    assert moved.json()["folder_id"] == second["id"]

    # The admin can open the customer's assessment in the editor and generate an advisory.
    current = admin_client.get(f"/api/assessments/{item['id']}").json()
    kb = application.state.knowledge_base
    from models.domain import AssessmentScope
    answers = {q.id: "yes" for q in kb.scope_questions(AssessmentScope.model_validate(current["scope"]))}
    current = admin_client.put(f"/api/assessments/{item['id']}", json={"title": current["title"], "answers": answers, "revision": current["revision"]}).json()
    report = admin_client.post("/api/evaluate", json={"assessment_id": item["id"], "revision": current["revision"], "title": current["title"],
                                                      "scope": current["scope"], "answers": answers}).json()
    listed = admin_client.get("/api/admin/reports").json()
    assert [r["id"] for r in listed] == [report["handle"]] and listed[0]["owner_email"] == CUSTOMER["email"]
    assert admin_client.delete(f"/api/admin/reports/{report['handle']}").status_code == 200
    assert admin_client.get("/api/admin/reports").json() == []

    assert admin_client.delete(f"/api/admin/assessments/{item['id']}").status_code == 200
    assert admin_client.delete(f"/api/admin/folders/{folder['id']}").status_code == 200
    assert admin_client.delete(f"/api/admin/folders/{folder['id']}").status_code == 404

    counts = admin_client.get("/api/admin/overview").json()["counts"]
    assert counts == {"users": 2, "admins": 1, "folders": 1, "assessments": 0, "reports": 0, "datasets": 0}


def test_admin_can_reassign_a_folder(admin_client, client, application):
    with make_client(application) as other_client:
        other = sign_up(other_client, OTHER)
        folder = client.post("/api/folders", json={"name": "Handover"}).json()
        moved = admin_client.patch(f"/api/admin/folders/{folder['id']}", json={"owner_id": other["id"]})
        assert moved.status_code == 200 and moved.json()["owner_email"] == OTHER["email"]
        assert client.get("/api/workspace").json()["folders"] == []
        assert other_client.get("/api/workspace").json()["folders"][0]["id"] == folder["id"]
        assert admin_client.patch(f"/api/admin/folders/{folder['id']}", json={"owner_id": "00000000-0000-0000-0000-000000000000"}).status_code == 404


# Admin bootstrap -------------------------------------------------------------------
def test_env_admin_is_created_and_claims_folders_from_before_accounts(monkeypatch, tmp_path):
    from services.storage import PersistentWorkspace
    legacy = PersistentWorkspace(tmp_path / "data")
    old_folder = legacy.create_folder("Made before accounts")
    monkeypatch.setenv("ADMIN_EMAIL", "Owner@Example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "owner-password-12")
    app = create_app(tmp_path / "data")
    create_app(tmp_path / "data")  # Restarting is safe.
    admins = [u for u in app.state.accounts.list_users() if u["role"] == "admin"]
    assert [u["email"] for u in admins] == ["owner@example.com"]
    assert app.state.workspace.folder_owner(old_folder["id"]) == admins[0]["id"]
    with make_client(app) as owner:
        log_in(owner, {"email": "owner@example.com", "password": "owner-password-12"})
        assert owner.get("/admin").status_code == 200


def test_env_admin_does_not_take_over_a_customer_account_without_its_password(monkeypatch, tmp_path):
    app = create_app(tmp_path / "data")
    with make_client(app) as squatter:
        sign_up(squatter, {"name": "Squatter", "email": "owner@example.com", "password": "squatter-pass-1"})
    monkeypatch.setenv("ADMIN_EMAIL", "owner@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "owner-password-12")
    restarted = create_app(tmp_path / "data")
    assert restarted.state.accounts.list_users()[0]["role"] == "customer"
    monkeypatch.setenv("ADMIN_PASSWORD", "squatter-pass-1-x")  # Still not their password.
    assert create_app(tmp_path / "data").state.accounts.list_users()[0]["role"] == "customer"


def test_env_admin_promotes_an_existing_account_with_the_matching_password(monkeypatch, tmp_path):
    app = create_app(tmp_path / "data")
    with make_client(app) as owner:
        sign_up(owner, {"name": "Owner", "email": "owner@example.com", "password": "owner-password-12"})
    monkeypatch.setenv("ADMIN_EMAIL", "owner@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "owner-password-12")
    assert create_app(tmp_path / "data").state.accounts.list_users()[0]["role"] == "admin"


def test_manage_command_sets_roles(monkeypatch, tmp_path, capsys):
    import manage
    app = create_app()
    with make_client(app) as customer:
        sign_up(customer)
    monkeypatch.setattr("sys.argv", ["manage.py", "create-admin", "--email", CUSTOMER["email"]])
    manage.main()
    assert "is now an admin" in capsys.readouterr().out
    with make_client(app) as customer:
        log_in(customer, CUSTOMER)
        customer.post("/api/admin-unlock", json={"password": CUSTOMER["password"]})
        assert customer.get("/api/admin/overview").status_code == 200
    monkeypatch.setattr("sys.argv", ["manage.py", "set-role", "--email", CUSTOMER["email"], "--role", "customer"])
    with pytest.raises(SystemExit, match="at least one admin"):
        manage.main()

def test_assessment_for_several_chosen_services_runs_end_to_end(client, application):
    from models.domain import AssessmentScope
    folder = client.post("/api/folders", json={"name": "Chosen"}).json()
    created = client.post("/api/assessments", json={"title": "S3 and EC2", "folder_id": folder["id"],
                                                    "scope": {"mode": "services", "service_ids": ["ec2", "s3"]}})
    assert created.status_code == 201, created.text
    item = created.json()
    assert item["scope"]["service_ids"] == ["s3", "ec2"]
    answers = {q.id: "yes" for q in application.state.knowledge_base.scope_questions(AssessmentScope.model_validate(item["scope"]))}
    item = client.put(f"/api/assessments/{item['id']}", json={"title": item["title"], "answers": answers, "revision": item["revision"]}).json()
    report = client.post("/api/evaluate", json={"assessment_id": item["id"], "revision": item["revision"], "title": item["title"],
                                                "scope": item["scope"], "answers": item["answers"]})
    assert report.status_code == 200, report.text
    assert {r["service_id"] for r in report.json()["report"]["recommendations"]} == {"s3", "ec2"}


def test_rejected_form_values_are_explained_in_plain_language(client):
    folder = client.post("/api/folders", json={"name": "Errors"}).json()
    response = client.post("/api/assessments", json={"title": "Bad", "folder_id": folder["id"], "scope": {"mode": "nope", "service_ids": "s3"}})
    assert response.status_code == 422
    assert response.json()["detail"] == "Please check what the assessment should cover and the chosen AWS services, then try again."
