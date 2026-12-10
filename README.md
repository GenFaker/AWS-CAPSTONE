# AWS BALLAN ADVISORY — Website Planner

Plan a website on AWS and review its deployment security. Compare a static site,
a serverless web app, and a site with a continuously running backend. Each path
shows a sample architecture, practical checks, and official AWS documentation.
The checklist rates stated plans. Remote server administration is outside scope.

This browser edition is maintained separately from the desktop application in the
parent directory.

## Deploy to Vercel

The web app includes a Vercel FastAPI entry point and an online storage backend.
To run it on Vercel, publish this repository's deployment files, connect a managed
PostgreSQL database, and set the production URL and workspace credentials.

1. Import the Git repository containing this README into Vercel. For the standalone
   web repository, leave **Root Directory** at the repository root.
2. Select **FastAPI** and leave the install, build, and output settings at their
   defaults. The frontend files are already included.
3. Add the six Production environment variables in the [Vercel deployment guide](DEPLOYMENT.md),
   deploy, and sign in at the configured domain.
4. Create a disposable assessment and confirm it and its advisory survive a redeploy.

The online workspace shares one login and one database. Local SQLite records stay
on your computer unless you migrate them separately. The local test suite covers
online configuration and authentication. Confirm the live Vercel build and database
connection in your own project using the deployment guide.

## Run locally

From the web repository root in PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe app.py
```

Open **http://127.0.0.1:8767** in your browser. From this repository, the existing
parent environment also works: `..\.venv\Scripts\python.exe app.py`.
Use `--port 8768` to choose another port.

The browser app has no PyWebView dependency. Its SQLite data lives in
`.runtime/` at the web repository root. Override this with `AEGIS_WEB_DATA_DIR`. It never reads or
modifies the desktop database by default. Existing compatible data can be copied
into that directory with both applications stopped; startup recovers unfiled records.

## Web experience

- An interactive website planner with expandable hosting, delivery, and backend steps.
- Website assessments cover hosting, data storage, backend compute and HTTP APIs,
  DNS and delivery, and security controls. Existing drafts that cover Compute need
  an answer to the new HTTP API question before generating a new advisory. Previously
  saved advisories retain their original rules and findings.
- Matte white/black/red design, folder-first navigation, and a unified Settings dialog for appearance and AI.
- Assessment requirements and risk dimensions use separate cards, prominent dimension
  headings, and per-card answer counts. Advisory findings also have separate risk cards.
- Assessment-derived charts; no simulated telemetry or claims of a live AWS scan.
- Folder search, sorting, renaming, and permanent folder deletion including all contained assessments, notes, and saved advisories. Individual record moves remain available.
- List views for folders and assessments, sorting, read-only records, explicit editing, individual
  record moves, and confirmed record deletion.
- Optional Claude and Groq narration, with a connection test in AI settings. Provider credentials
  remain in session memory, not persisted. The deterministic rule engine owns findings.

By default this runs as a **single-user local web application** with SQLite storage.
Online mode uses PostgreSQL and a password-protected shared workspace; see [DEPLOYMENT.md](DEPLOYMENT.md).
It is not a multi-tenant service: everyone using the workspace login shares the same records.

## Dataset review

The supplied JSONL contained 1,200 parseable rows across six cloud providers.
AWS accounted for 208 rows and 173 distinct descriptions. Of those 208 rows, 204
marked the CVE as unavailable. Duplicate descriptions and unverified CVE labels limit
the dataset's use as a benchmark or source of prevalence estimates.

Selected AWS descriptions informed defensive checks for S3 public access, RDS
private access, IAM permissions, Lambda log hygiene, and API Gateway authorization,
logging, and throttling. The rule actions link to official AWS documentation and
the knowledge base's review metadata records the selected example IDs. The web app
ships with the curated rule matrix only. Raw examples, code, and proofs of concept
are excluded from the app and its AI inputs.

## Validation

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Browser checks require Chrome and an isolated test server. Set `AEGIS_WEB_DATA_DIR`
to a temporary folder and start `python app.py --port 8771`; then run
`python tests/folder_workflow_browser.py`. Do not run write-oriented tests against personal data.

## Claude and Groq diagnostics

Claude and Groq are the only hosted integrations. Offline mode remains available
for deterministic guidance and clearly labeled fallback; it is not an API provider.
Defaults: `claude-sonnet-5-5` and Groq `qwen/qwen3.8-27b` (preview).
You can override the model with an identifier available to your provider account.

Open **Settings → AI explanations**, select the provider, enter the API key, and click **Test
connection**. This generates a small synthetic explanation to check authentication,
model access, and output validation; usage charges may apply. Save the settings,
then generate a new advisory. Existing saved snapshots remain unchanged.
Authentication, quota, unavailable-model, timeout, and invalid-output failures are
shown explicitly. A fallback result is labeled offline, never as successful AI output.
Keys remain in session memory and survive in-app home navigation; refreshing or
closing the page clears them. Do not put keys in source files or GitHub.

Provider contract and persistence tests use mocked HTTP, not live credentials.
Model lifecycle references:
- https://console.groq.com/docs/deprecations
- https://platform.claude.com/docs/en/about-claude/model-deprecations
