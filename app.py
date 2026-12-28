"""AWS Web Advisory: plan an AWS website and review its security before launch.

Accounts have a role of "customer" or "admin". Customers manage their own
folders, assessments, and advisories. Admins also get /admin, a dashboard for
every record in the database. Every guard is enforced on the server.

Run ``python app.py`` and open the printed URL.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict, deque
from datetime import datetime, timezone
from pathlib import Path
import socket
import time
import weakref
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from urllib.parse import quote, unquote

from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
import uvicorn

from models.accounts import (
    AdminAssessmentCreate, AdminAssessmentUpdate, AdminDatasetUpdate, AdminFolderCreate, AdminFolderUpdate,
    AdminUnlockIn, AdminUserCreate, AdminUserUpdate, LoginIn, PasswordIn, ProfileIn, SignupIn,
)
from models.domain import (Answer, AssessmentRequest, AssessmentResult, AssessmentScope, Evidence, ExpertReview, ExplainRequest,
                           ProviderSettings, ReviewRequest)
from models.workspace import AssessmentCreate, AssessmentMove, AssessmentUpdate, FolderCreate, FolderRemoval, FolderRename
from services.accounts import ADMIN_UNLOCK_MINUTES, SESSION_DAYS, Accounts
from services.config import Settings, load_dotenv
from services.datasets import MAX_DATASET_BYTES, Datasets
from services.embeddings import EmbeddingUnavailable
from services.evaluator import KnowledgeBase, RuleEvaluator
from services.explain import explain_service, offline_explanations
from services.knowledge import BUILT_IN, KnowledgeIndex, notes_from
from services.llm_client import ProviderError, model_name
from services.report import AdvisoryReport
from services.storage import PersistentWorkspace, StorageConflict, StorageError, StorageNotFound, _identifier

ROOT = Path(__file__).resolve().parent
PAGES = ROOT / "static" / "pages"
FINISHED = "This assessment is finished and its advisory is saved. Start a new assessment for a separate change."
MAX_BODY_BYTES = 256 * 1024  # Fits 20,000-character notes, including escaped Unicode.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


OFFLINE_NOTICE = "Explanations come from the rules and the retrieved dataset passages."
SEARCH_OFFLINE_NOTICE = ("Dataset search was unavailable when this advisory was made, so findings have no retrieved evidence. "
                         "The results and recommended actions are unaffected.")


def add_knowledge(result: AssessmentResult, knowledge: KnowledgeIndex, datasets: Datasets, kb: KnowledgeBase) -> AssessmentResult:
    """Attach retrieved evidence and rule-based explanations to a finished result. Runs in a worker thread.

    Only new datasets are indexed here, and only for a moment: anything larger is indexed at upload.
    """
    try:
        knowledge.refresh(seconds=20)
        evidence = knowledge.retrieve(result)
        result = result.model_copy(update={"finding_evidence": evidence, "dataset_notes": notes_from(result, evidence),
                                           "provider_notice": OFFLINE_NOTICE})
    except EmbeddingUnavailable as error:
        print(f"Knowledge search is unavailable: {error.__cause__ or error}", flush=True)
        result = datasets.attach_notes(result).model_copy(update={"provider_notice": SEARCH_OFFLINE_NOTICE})
    return result.model_copy(update={"finding_explanations": offline_explanations(result, kb), "ai_explanations": {}})


def stop_retrying(saved: AssessmentResult, service_id: str) -> None:
    """After a failed AI request, keep this service's rule-based text until an admin asks again."""
    for service in saved.recommendations:
        for risk in service.risks if service.service_id == service_id else []:
            explanation = saved.finding_explanations.get(risk.id)
            if explanation is not None and explanation.generator == "offline":
                explanation.notice = "The AI request for this service failed. This text comes from the rules and datasets instead."


def harden(response: Response) -> Response:
    response.headers.update({
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Cache-Control": "no-store",
        "Content-Security-Policy": CSP,
    })
    return response


def reject(detail: str, status_code: int) -> Response:
    return harden(JSONResponse({"detail": detail}, status_code=status_code))


class LoginLimiter:
    """Slow down password guessing: at most `limit` failures per key per window."""

    def __init__(self, limit: int = 8, window: float = 900) -> None:
        self.limit, self.window = limit, window
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        entries = self._failures[key]
        while entries and entries[0] < time.monotonic() - self.window:
            entries.popleft()
        return entries

    def blocked(self, key: str) -> bool:
        return len(self._recent(key)) >= self.limit

    def fail(self, key: str) -> None:
        self._recent(key).append(time.monotonic())

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)


def create_app(data_directory: Path | None = None) -> FastAPI:
    settings = Settings.from_environment(data_directory)
    kb = KnowledgeBase(ROOT / "data" / "knowledge_base.json")
    if settings.database_url:
        from services.postgres_storage import PostgresWorkspace
        workspace: PersistentWorkspace = PostgresWorkspace(settings.database_url)
    else:
        workspace = PersistentWorkspace(settings.data_dir)
    accounts = Accounts(workspace)
    datasets = Datasets(workspace)
    knowledge_index = KnowledgeIndex(workspace, kb)
    if settings.admin_email and settings.admin_password:
        if accounts.ensure_admin(settings.admin_email, settings.admin_password) is None:
            print(f"ADMIN_EMAIL {settings.admin_email} belongs to a customer account and ADMIN_PASSWORD "
                  "does not match it, so it was not promoted. Use: python manage.py set-role", flush=True)
    try:
        ai = ProviderSettings(provider=settings.ai_provider if settings.ai_api_key else "mock",
                              api_key=settings.ai_api_key, model=settings.ai_model)
    except ValueError as error:
        raise RuntimeError("AI_MODEL contains unsupported characters.") from error
    generation_lock = asyncio.Semaphore(2)
    ai_requests = asyncio.Semaphore(4)
    explaining: weakref.WeakValueDictionary[tuple[str, str], asyncio.Lock] = weakref.WeakValueDictionary()
    limiter = LoginLimiter()
    explain_limiter = LoginLimiter(limit=60)    # AI requests cost money: about five full advisories per user per window.
    cookie_name = "__Host-session" if settings.cookie_secure else "session"

    app = FastAPI(title="AWS Web Advisory", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    app.state.knowledge_base = kb
    app.state.workspace = workspace
    app.state.accounts = accounts
    app.state.datasets = datasets
    app.state.knowledge_index = knowledge_index
    app.state.limiter = limiter

    # Request guard -----------------------------------------------------------
    @app.middleware("http")
    async def guard(request: Request, call_next):
        """Block DNS rebinding, cross-site writes, and oversized bodies."""
        if settings.online:
            if request.url.netloc != settings.public_host:
                return reject("This application host is not configured.", 403)
            expected_origin = settings.public_origin
        else:
            if request.url.hostname not in {"127.0.0.1", "localhost"}:
                return reject("Only local application hosts are allowed.", 403)
            expected_origin = str(request.base_url).rstrip("/")
        origin = request.headers.get("origin")
        if origin and origin != expected_origin:
            return reject("Cross-origin requests are not allowed.", 403)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            # A custom header cannot be sent cross-site without a CORS preflight we never grant.
            if request.url.path.startswith("/api/") and request.headers.get("x-requested-with") != "fetch":
                return reject("Missing request header.", 403)
            limit = MAX_BODY_BYTES
            if request.method == "POST" and request.url.path == "/api/admin/datasets":
                limit = MAX_DATASET_BYTES + 1024
            body = bytearray()
            async for chunk in request.stream():
                body.extend(chunk)
                if len(body) > limit:
                    return reject("Each dataset file can be at most 4 MB." if limit > MAX_BODY_BYTES
                                  else "Request is too large.", 413)
            request._body = bytes(body)
        return harden(await call_next(request))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError):
        # The default response echoes input, which might include a password.
        fields = sorted({str(e["loc"][-1]) for e in error.errors() if e.get("loc")})
        if "folder_id" in fields:
            return JSONResponse({"detail": "Choose an existing folder."}, status_code=422)
        labels = {"title": "the name", "name": "the name", "email": "the email address", "password": "the password",
                  "current_password": "the current password", "new_password": "the new password", "role": "the role",
                  "notes": "the planning notes", "plan_status": "the status", "answers": "the answers", "owner_id": "the owner",
                  "scope": "what the assessment should cover", "mode": "what the assessment should cover",
                  "categories": "what the assessment should cover", "service_id": "the chosen AWS services",
                  "service_ids": "the chosen AWS services"}
        named = list(dict.fromkeys(labels[field] for field in fields if field in labels))
        message = f"Please check {' and '.join(named)}, then try again." if named else "Something in this form wasn't accepted. Refresh the page and try again."
        return JSONResponse({"detail": message}, status_code=422)

    @app.exception_handler(StorageConflict)
    async def storage_conflict(_: Request, error: StorageConflict):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.exception_handler(StorageNotFound)
    async def storage_not_found(_: Request, error: StorageNotFound):
        return JSONResponse({"detail": "That item could not be found."}, status_code=404)

    @app.exception_handler(StorageError)
    async def storage_error(_: Request, error: StorageError):
        return JSONResponse({"detail": "The database is unavailable. Try again shortly."}, status_code=500)

    # Sessions and guards -------------------------------------------------------
    def session_user(request: Request) -> dict[str, Any] | None:
        if not hasattr(request.state, "user"):
            request.state.user = accounts.session_user(request.cookies.get(cookie_name))
        return request.state.user

    def require_user(request: Request) -> dict[str, Any]:
        user = session_user(request)
        if user is None:
            raise HTTPException(status_code=401, detail="Sign in to continue.")
        return user

    def require_admin(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        if user["role"] != "admin":
            raise HTTPException(status_code=403, detail="Admin access is required.")
        return user

    def require_admin_unlocked(request: Request, user: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
        # The dashboard can change every record, so it asks for the admin's password again (428 tells the page to ask).
        if not accounts.admin_unlocked(request.cookies.get(cookie_name)):
            raise HTTPException(status_code=428, detail="Confirm your password to open the admin dashboard.")
        return user

    def start_session(response: Response, user: dict[str, Any]) -> None:
        response.set_cookie(cookie_name, accounts.create_session(user["id"]), max_age=SESSION_DAYS * 86400,
                            httponly=True, secure=settings.cookie_secure, samesite="lax", path="/")

    def allowed(user: dict[str, Any], owner_id: str | None) -> bool:
        return user["role"] == "admin" or owner_id == user["id"]

    def own_folder(user: dict[str, Any], folder_id: str) -> None:
        if not allowed(user, workspace.folder_owner(folder_id)):
            raise StorageNotFound("Folder not found.")

    def own_assessment(user: dict[str, Any], assessment_id: str) -> None:
        if not allowed(user, workspace.assessment_owner(assessment_id)):
            raise StorageNotFound("Assessment not found.")

    def own_report(user: dict[str, Any], report_id: str) -> dict[str, Any]:
        meta = workspace.report_meta(report_id)
        if not allowed(user, meta["owner_id"]):
            raise StorageNotFound("Report not found.")
        return meta

    # Pages ---------------------------------------------------------------------
    def page(name: str, status_code: int = 200) -> HTMLResponse:
        return HTMLResponse((PAGES / f"{name}.html").read_text(encoding="utf-8"), status_code=status_code)

    def to_login(path: str) -> RedirectResponse:
        return RedirectResponse(f"/login?next={path}", status_code=303)

    @app.get("/", response_class=HTMLResponse)
    async def home():
        return page("home")

    @app.get("/login", response_class=HTMLResponse)
    async def login_page(request: Request):
        return RedirectResponse("/app", status_code=303) if session_user(request) else page("login")

    @app.get("/signup", response_class=HTMLResponse)
    async def signup_page(request: Request):
        return RedirectResponse("/app", status_code=303) if session_user(request) else page("signup")

    @app.get("/app", response_class=HTMLResponse)
    async def app_page(request: Request):
        return page("app") if session_user(request) else to_login("/app")

    @app.get("/account", response_class=HTMLResponse)
    async def account_page(request: Request):
        return page("account") if session_user(request) else to_login("/account")

    @app.get("/admin", response_class=HTMLResponse)
    async def admin_page(request: Request):
        user = session_user(request)
        if user is None:
            return to_login("/admin")
        return page("admin") if user["role"] == "admin" else page("forbidden", 403)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    # Authentication --------------------------------------------------------------
    @app.post("/api/auth/signup", status_code=201)
    async def signup(payload: SignupIn, response: Response) -> dict:
        user = accounts.create_user(payload.email, payload.name, payload.password)
        start_session(response, user)
        return {"user": user}

    @app.post("/api/auth/login")
    async def login(payload: LoginIn, request: Request, response: Response) -> dict:
        key = f"{request.client.host if request.client else ''}|{payload.email}"
        if limiter.blocked(key):
            raise HTTPException(status_code=429, detail="Too many attempts. Wait 15 minutes and try again.")
        user = accounts.authenticate(payload.email, payload.password)
        if user is None:
            limiter.fail(key)
            raise HTTPException(status_code=401, detail="Email or password is incorrect.")
        limiter.reset(key)
        start_session(response, user)
        return {"user": user}

    @app.post("/api/auth/logout")
    async def logout(request: Request, response: Response) -> dict:
        accounts.delete_session(request.cookies.get(cookie_name))
        response.delete_cookie(cookie_name, path="/", secure=settings.cookie_secure, httponly=True, samesite="lax")
        return {"ok": True}

    @app.get("/api/session")
    async def session(request: Request) -> dict:
        """Who is signed in, or null. Lets public pages pick their header links."""
        return {"user": session_user(request)}

    @app.get("/api/me")
    async def me(user: dict = Depends(require_user)) -> dict:
        return {"user": user}

    @app.patch("/api/me")
    async def update_me(payload: ProfileIn, user: dict = Depends(require_user)) -> dict:
        if not accounts.check_password(user["id"], payload.current_password):
            raise HTTPException(status_code=400, detail="Your current password is incorrect.")
        return {"user": accounts.update_user(user["id"], name=payload.name, email=payload.email)}

    @app.post("/api/me/password")
    async def change_password(payload: PasswordIn, response: Response, user: dict = Depends(require_user)) -> dict:
        if not accounts.check_password(user["id"], payload.current_password):
            raise HTTPException(status_code=400, detail="Your current password is incorrect.")
        updated = accounts.update_user(user["id"], password=payload.new_password)  # Ends every session.
        start_session(response, updated)
        return {"user": updated}

    # Customer workspace (owner-scoped) -----------------------------------------
    api = APIRouter(prefix="/api", dependencies=[Depends(require_user)])

    @api.get("/knowledge")
    async def knowledge() -> dict:
        return kb.public_data()

    @api.get("/workspace")
    async def workspace_overview(user: dict = Depends(require_user)) -> dict:
        return {"folders": workspace.list_folders(owner_id=user["id"]),
                "assessments": workspace.list_assessments(owner_id=user["id"])}

    @api.post("/folders", status_code=201)
    async def create_folder(payload: FolderCreate, user: dict = Depends(require_user)) -> dict:
        return workspace.create_folder(payload.name, owner_id=user["id"])

    @api.patch("/folders/{folder_id}")
    async def rename_folder(folder_id: str, payload: FolderRename, user: dict = Depends(require_user)) -> dict:
        own_folder(user, folder_id)
        return workspace.rename_folder(folder_id, payload.name, payload.revision)

    @api.delete("/folders/{folder_id}")
    async def delete_folder(folder_id: str, payload: FolderRemoval, user: dict = Depends(require_user)) -> dict:
        own_folder(user, folder_id)
        return workspace.delete_folder(folder_id, payload.revision)

    def ensure_open(assessment: dict) -> None:
        """An assessment is finished once its advisory exists: no more edits or advisories."""
        if assessment.get("reports"):
            raise HTTPException(status_code=409, detail=FINISHED)

    @api.post("/assessments", status_code=201)
    async def create_assessment(payload: AssessmentCreate, user: dict = Depends(require_user)) -> dict:
        own_folder(user, payload.folder_id)
        try:
            scope = kb.normalize_scope(payload.scope)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        return workspace.create_assessment(payload.title.strip(), scope.model_dump(mode="json"), payload.folder_id)

    @api.get("/assessments/{assessment_id}")
    async def get_assessment(assessment_id: str, user: dict = Depends(require_user)) -> dict:
        own_assessment(user, assessment_id)
        assessment = workspace.get_assessment(assessment_id)
        if assessment is None:
            raise StorageNotFound("Assessment not found.")
        return assessment

    @api.put("/assessments/{assessment_id}")
    async def save_assessment(assessment_id: str, payload: AssessmentUpdate, user: dict = Depends(require_user)) -> dict:
        own_assessment(user, assessment_id)
        assessment = workspace.get_assessment(assessment_id)
        ensure_open(assessment)
        scope = AssessmentScope.model_validate(assessment["scope"])
        if set(payload.answers) - {q.id for q in kb.scope_questions(scope)}:
            raise HTTPException(status_code=422, detail="Draft contains answers outside its assessment scope.")
        if payload.selected_category is not None and payload.selected_category not in kb.scope_categories(scope):
            raise HTTPException(status_code=422, detail="Selected category is outside this assessment scope.")
        return workspace.save_assessment(
            assessment_id, title=payload.title.strip(), answers=payload.answers, notes=payload.notes,
            plan_status=payload.plan_status, expected_revision=payload.revision,
            selected_category=payload.selected_category)

    @api.patch("/assessments/{assessment_id}/folder")
    async def move_assessment(assessment_id: str, payload: AssessmentMove, user: dict = Depends(require_user)) -> dict:
        own_assessment(user, assessment_id)
        own_folder(user, payload.folder_id)
        return workspace.move_assessment(assessment_id, payload.folder_id, payload.revision)

    @api.delete("/assessments/{assessment_id}")
    async def delete_assessment(assessment_id: str, revision: int, user: dict = Depends(require_user)) -> dict:
        own_assessment(user, assessment_id)
        if revision < 1:
            raise HTTPException(status_code=422, detail="A current assessment revision is required.")
        if not workspace.delete_assessment(assessment_id, revision):
            raise StorageNotFound("Assessment not found.")
        return {"deleted": True}

    @api.post("/evaluate")
    async def evaluate(payload: AssessmentRequest, user: dict = Depends(require_user)) -> dict:
        own_assessment(user, payload.assessment_id)
        try:
            scope = kb.normalize_scope(payload.scope)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        assessment = workspace.get_assessment(payload.assessment_id)
        ensure_open(assessment)
        answers = {key: str(value.value) for key, value in payload.answers.items()}
        if (payload.revision != assessment["revision"] or scope.model_dump(mode="json") != assessment["scope"]
                or answers != assessment["answers"] or payload.title.strip() != assessment["title"]):
            raise HTTPException(status_code=409, detail="Save the current draft before generating its advisory.")
        try:
            result = RuleEvaluator(kb).evaluate(payload.title.strip(), payload.answers, scope)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        async with generation_lock:
            result = await asyncio.to_thread(add_knowledge, result, knowledge_index, datasets, kb)
        result.provider_requested = ai.provider
        # No await between this check and the save, so two requests cannot both finish it.
        ensure_open(workspace.get_assessment(payload.assessment_id))
        snapshot = workspace.save_report(payload.assessment_id, result, payload.revision)
        return {"report": result.model_dump(mode="json"), "handle": snapshot["id"],
                "assessment": workspace.get_assessment(payload.assessment_id)}

    @api.get("/reports/{report_id}")
    async def get_report(report_id: str, user: dict = Depends(require_user)) -> dict:
        meta = own_report(user, report_id)
        result = workspace.get_report(report_id)
        return {"report": result.model_dump(mode="json"), "handle": report_id, "assessment_id": meta["assessment_id"],
                "ai_enabled": ai.provider != "mock", "can_review": user["role"] == "admin"}

    @api.post("/reports/{report_id}/explain")
    async def explain(report_id: str, payload: ExplainRequest, user: dict = Depends(require_user)) -> dict:
        """Write AI explanations for one service's findings and save them with the advisory."""
        own_report(user, report_id)
        is_admin = user["role"] == "admin"      # Retries and the provider's reason are for checking the setup.
        if ai.provider == "mock":
            raise HTTPException(status_code=409, detail="No AI provider is set up on this site.")
        lock = explaining.setdefault((report_id, payload.service_id), asyncio.Lock())
        async with lock, ai_requests:
            result = workspace.get_report(report_id)   # Read inside the lock, so a second tab reuses the first one's text.
            if explain_limiter.blocked(user["id"]):
                raise HTTPException(status_code=429, detail="Too many AI requests. Wait 15 minutes and try again.")
            try:
                explained = await explain_service(result, payload.service_id, ai, kb, retry=payload.retry and is_admin)
            except ProviderError as error:
                explain_limiter.fail(user["id"])
                # Remembered with the advisory, so opening the service again does not pay for another attempt.
                workspace.update_report(report_id, lambda saved: stop_retrying(saved, payload.service_id))
                raise HTTPException(status_code=502, detail=str(error) if is_admin else "AI explanations are unavailable right now.") from None
            if explained:
                explain_limiter.fail(user["id"])

                def save(saved: AssessmentResult) -> None:
                    for risk_id, explanation in explained.items():
                        if saved.finding_explanations[risk_id].generator == "offline":   # Never replace text already written or reviewed.
                            saved.finding_explanations[risk_id] = explanation
                    if any(item.generator == ai.provider for item in saved.finding_explanations.values()):
                        saved.provider_used = ai.provider
                        saved.provider_notice = (f"Findings marked as AI were explained by {ai.provider.title()} from the retrieved passages. AI text is "
                                                 "not reviewed by an expert unless it says so. The rule engine alone sets services, statuses, "
                                                 "priorities, actions and references.")
                result = workspace.update_report(report_id, save)
        return {"explanations": {key: value.model_dump(mode="json") for key, value in result.finding_explanations.items()},
                "provider_notice": result.provider_notice}

    @api.get("/reports/{report_id}/export")
    async def export(report_id: str, format: str = "md", user: dict = Depends(require_user)) -> Response:
        if format not in {"md", "txt"}:
            raise HTTPException(status_code=400, detail="Choose md or txt export.")
        own_report(user, report_id)
        report = AdvisoryReport(workspace.get_report(report_id))
        content = report.to_markdown() if format == "md" else report.to_text()
        return Response(content, media_type="text/markdown" if format == "md" else "text/plain",
                        headers={"Content-Disposition": f'attachment; filename="{report.filename(format)}"'})

    app.include_router(api)

    # Admin dashboard API --------------------------------------------------------
    @app.post("/api/admin-unlock")
    async def admin_unlock(payload: AdminUnlockIn, request: Request, user: dict = Depends(require_admin)) -> dict:
        if not accounts.check_password(user["id"], payload.password):
            raise HTTPException(status_code=400, detail="That password is incorrect.")
        accounts.unlock_admin(request.cookies.get(cookie_name))
        return {"unlocked": True, "minutes": ADMIN_UNLOCK_MINUTES}

    admin = APIRouter(prefix="/api/admin", dependencies=[Depends(require_admin_unlocked)])

    def ai_status() -> dict:
        return {"provider": ai.provider, "model": model_name(ai),
                "configured_provider": settings.ai_provider,
                "missing_key": settings.ai_provider != "mock" and not settings.ai_api_key}

    @admin.get("/overview")
    async def overview() -> dict:
        return {"counts": {**workspace.counts(), "datasets": datasets.count()["total"]}, "ai": ai_status(), "knowledge_base": kb.version,
                "database": "PostgreSQL" if settings.database_url else "SQLite"}

    @admin.post("/ai-test")
    async def ai_test() -> dict:
        """Explain one made-up finding with the real prompt and checks. Nothing from a real advisory is sent."""
        if ai.provider == "mock":
            return {"ok": True, **ai_status(), "message": f"{OFFLINE_NOTICE} No AI provider is set up."}
        scope = AssessmentScope(mode="single", service_id="s3")
        sample = RuleEvaluator(kb).evaluate("Connection test", {q.id: Answer.NO if q.kind == "control" else Answer.YES for q in kb.scope_questions(scope)}, scope)
        sample.recommendations[0].risks = [risk for risk in sample.recommendations[0].risks if risk.dimension == "Network Security"]
        risk = sample.recommendations[0].risks[0]
        guidance = next(q.help for q in kb.questions if q.id == risk.source_question_id)
        sample.finding_evidence = {risk.id: [Evidence(ref="K1", source_type="knowledge_base", source="Advisory rule matrix", source_id=BUILT_IN,
                                                      passage_id="test", locator="Checklist guidance", excerpt=guidance, similarity=1)]}
        sample.finding_explanations = offline_explanations(sample, kb)
        try:
            async with generation_lock:
                explained = await explain_service(sample, "s3", ai, kb)
        except ProviderError as error:
            return {"ok": False, **ai_status(), "message": str(error)}
        notice = explained[risk.id].notice
        return {"ok": not notice, **ai_status(), "message": notice or f"{ai.provider.title()} answered, and its explanation passed the grounding checks."}

    @admin.get("/users")
    async def admin_users() -> list[dict]:
        return accounts.list_users()

    @admin.post("/users", status_code=201)
    async def admin_create_user(payload: AdminUserCreate) -> dict:
        return accounts.create_user(payload.email, payload.name, payload.password, payload.role)

    @admin.patch("/users/{user_id}")
    async def admin_update_user(user_id: str, payload: AdminUserUpdate) -> dict:
        return accounts.update_user(user_id, name=payload.name, email=payload.email,
                                    role=payload.role, password=payload.password)

    @admin.delete("/users/{user_id}")
    async def admin_delete_user(user_id: str, current: dict = Depends(require_admin)) -> dict:
        if user_id == current["id"]:
            raise HTTPException(status_code=409, detail="You cannot delete your own account here.")
        accounts.delete_user(user_id)
        return {"deleted": True}

    @admin.get("/folders")
    async def admin_folders() -> list[dict]:
        return workspace.admin_folders()

    @admin.post("/folders", status_code=201)
    async def admin_create_folder(payload: AdminFolderCreate) -> dict:
        return workspace.create_folder(payload.name, owner_id=payload.owner_id)

    @admin.patch("/folders/{folder_id}")
    async def admin_update_folder(folder_id: str, payload: AdminFolderUpdate) -> dict:
        workspace.folder_owner(folder_id)
        if payload.name is not None:
            current = next(f for f in workspace.list_folders() if f["id"] == _identifier(folder_id))
            workspace.rename_folder(folder_id, payload.name, current["revision"])
        if payload.owner_id is not None:
            workspace.set_folder_owner(folder_id, payload.owner_id)
        return next(f for f in workspace.admin_folders() if f["id"] == _identifier(folder_id))

    @admin.delete("/folders/{folder_id}")
    async def admin_delete_folder(folder_id: str) -> dict:
        workspace.folder_owner(folder_id)
        current = next(f for f in workspace.list_folders() if f["id"] == _identifier(folder_id))
        return workspace.delete_folder(folder_id, current["revision"])

    @admin.get("/assessments")
    async def admin_assessments() -> list[dict]:
        return workspace.admin_assessments()

    @admin.post("/assessments", status_code=201)
    async def admin_create_assessment(payload: AdminAssessmentCreate) -> dict:
        workspace.folder_owner(payload.folder_id)
        try:
            scope = kb.normalize_scope(payload.scope)
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None
        return workspace.create_assessment(payload.title, scope.model_dump(mode="json"), payload.folder_id)

    @admin.patch("/assessments/{assessment_id}")
    async def admin_update_assessment(assessment_id: str, payload: AdminAssessmentUpdate) -> dict:
        current = workspace.get_assessment(assessment_id)
        if current is None:
            raise StorageNotFound("Assessment not found.")
        if payload.folder_id is not None and payload.folder_id != current["folder_id"]:
            current = workspace.move_assessment(assessment_id, payload.folder_id, current["revision"])
        if any(value is not None for value in (payload.title, payload.plan_status, payload.notes)):
            current = workspace.save_assessment(
                assessment_id, title=(payload.title or current["title"]).strip(), answers=current["answers"],
                notes=current["notes"] if payload.notes is None else payload.notes,
                plan_status=payload.plan_status or current["plan_status"],
                expected_revision=current["revision"], selected_category=current["selected_category"])
        return current

    @admin.delete("/assessments/{assessment_id}")
    async def admin_delete_assessment(assessment_id: str) -> dict:
        current = workspace.get_assessment(assessment_id)
        if current is None or not workspace.delete_assessment(assessment_id, current["revision"]):
            raise StorageNotFound("Assessment not found.")
        return {"deleted": True}

    @admin.get("/reports")
    async def admin_reports() -> list[dict]:
        return workspace.admin_reports()

    @admin.delete("/reports/{report_id}")
    async def admin_delete_report(report_id: str) -> dict:
        if not workspace.delete_report(report_id):
            raise StorageNotFound("Report not found.")
        return {"deleted": True}

    @admin.put("/reports/{report_id}/reviews/{risk_id}")
    async def admin_review_explanation(report_id: str, risk_id: str, payload: ReviewRequest, current: dict = Depends(require_admin)) -> dict:
        """Record or withdraw an expert review of one AI explanation. The text and the finding stay as they are."""
        def change(saved: AssessmentResult) -> None:
            explanation = saved.finding_explanations.get(risk_id)
            if explanation is None or explanation.generator == "offline":
                raise StorageNotFound("There is no AI explanation to review.")
            explanation.review = ExpertReview(reviewer=current["name"], reviewed_at=datetime.now(timezone.utc)) if payload.reviewed else None
        result = workspace.update_report(report_id, change)
        return {"explanation": result.finding_explanations[risk_id].model_dump(mode="json")}

    def with_index(rows: list[dict]) -> list[dict]:
        status = knowledge_index.status()
        return [{**row, "index": status.get(row["id"])} for row in rows]

    @admin.get("/datasets")
    async def admin_datasets() -> list[dict]:
        return with_index(datasets.list())

    @admin.post("/knowledge/index")
    async def admin_index(source: str | None = None) -> dict:
        """Index what is new, or rebuild one dataset (`source`) or everything (`source=all`).

        Stops after 60 seconds with done=false; calling again without `source` carries on.
        """
        try:
            done = await asyncio.to_thread(knowledge_index.refresh, 60, source)
        except EmbeddingUnavailable:
            raise HTTPException(status_code=503, detail="The embedding model could not run on this server. Advisories use word matching until it can.") from None
        return {"done": done, "sources": knowledge_index.status()}

    @admin.post("/datasets", status_code=201)
    async def admin_upload_dataset(request: Request, current: dict = Depends(require_admin)) -> dict:
        # The file arrives as the raw request body; its name travels URL-encoded in a header.
        filename = unquote(request.headers.get("x-file-name", ""))
        description = unquote(request.headers.get("x-description", ""))
        try:
            return datasets.add(filename, await request.body(), content_type=request.headers.get("content-type", ""),
                                description=description, uploaded_by=current["email"])
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from None

    @admin.patch("/datasets/{dataset_id}")
    async def admin_update_dataset(dataset_id: str, payload: AdminDatasetUpdate) -> dict:
        return datasets.update(dataset_id, name=payload.name, description=payload.description, active=payload.active)

    @admin.delete("/datasets/{dataset_id}")
    async def admin_delete_dataset(dataset_id: str) -> dict:
        datasets.delete(dataset_id)
        return {"deleted": True}

    @admin.get("/datasets/{dataset_id}/text")
    async def admin_dataset_text(dataset_id: str) -> dict:
        meta = datasets.get(dataset_id)
        return {"dataset": meta, "text": datasets.text(dataset_id), "truncated": meta["text_chars"] > 20_000}

    @admin.get("/datasets/{dataset_id}/download")
    async def admin_dataset_download(dataset_id: str) -> Response:
        filename, data = datasets.file(dataset_id)
        # Always a download, never rendered, so an uploaded HTML or SVG file cannot run in the site.
        return Response(data, media_type="application/octet-stream", headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"})

    app.include_router(admin)
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
    return app



def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="AWS Web Advisory web app")
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        server_socket.bind(("127.0.0.1", args.port))
    except OSError:
        server_socket.close()
        parser.exit(1, "Could not open the port. Close the other server or choose another --port.\n")
    application = create_app()
    print(f"AWS Web Advisory is running at http://127.0.0.1:{server_socket.getsockname()[1]}", flush=True)
    uvicorn.Server(uvicorn.Config(application, log_level="warning", access_log=False)).run(sockets=[server_socket])


if __name__ == "__main__":
    main()
