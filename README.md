# AWS Web Advisory · AWS website planner

Plan a website on AWS and review its security before launch. Customers create an
account, answer a checklist about the AWS services they plan to use, and get a
saved advisory with control gaps, recommended actions, and official AWS guides.
Admins manage every account and record from a dashboard at `/admin`.

Advisories describe a stated plan, not a live scan of an AWS account. The rule
matrix is a draft research instrument and still needs AWS expert review.

## Run it locally

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env      # then set ADMIN_EMAIL and ADMIN_PASSWORD
.venv\Scripts\python.exe app.py
```

Open **http://127.0.0.1:8767**. Use `--port 8768` to pick another port.
Data is stored in SQLite at `.runtime/assessments/aegis.sqlite3`.

## Log in as admin

Pick one:

- **`.env` (recommended):** set `ADMIN_EMAIL` and `ADMIN_PASSWORD` (12+ characters),
  start the app, and log in at `/login` with them. The app creates that admin account
  on startup. If someone already registered that email, it is promoted only when
  `ADMIN_PASSWORD` matches their password, so nobody can claim admin by signing up first.
- **Command line:** `python manage.py create-admin --email you@example.com` creates an
  admin (it asks for a password) or promotes an existing account.

Other commands: `python manage.py set-role --email someone@example.com --role customer`
and `python manage.py list-users`. Admins can also change roles in **Admin → Users**.
The app always keeps at least one admin.

Folders created before accounts existed are given to the first admin, so no data is lost.

## What's in it

| Page | Who | What |
| --- | --- | --- |
| `/` | Everyone | Hosting options and how the tool works |
| `/signup`, `/login` | Everyone | New accounts are always customers |
| `/app` | Signed in | Your folders, the assessment checklist (autosaves), and advisories with Markdown/text export |
| `/account` | Signed in | Update your name, email, and password |
| `/admin` | Admins | Overview, plus add/edit/delete for users, folders, assessments, and advisories |

## How findings are explained

The rule engine decides every finding, status, priority and recommended action. The
explanation layer only adds wording and sources, and cannot save a change to anything else.

1. **Index.** An uploaded dataset is split into passages (CSV and JSON by record, PDF by page,
   text by paragraph), embedded with a small model that runs on the server
   (`data/embedding/`, no outside service), and stored in the same database. Each file is
   fingerprinted, so it is only indexed again when its content or the indexing code changes.
2. **Retrieve.** For each finding, the app searches with the service, the risk, the checklist
   question and your stated needs. A passage about the same service that fits a different
   finding better, or is not close enough, is left out.
3. **Explain.** Every finding gets the same parts: why it matters, how your answers relate to it,
   potential consequences, recommended action, and supporting knowledge with its source. Without
   an AI key this text is assembled from the rules and the retrieved passages. With one, opening
   a service asks the AI to write it, and the result is saved in the advisory.
4. **Check.** AI text is dropped, and the assembled text kept, if it cites a source that was not
   retrieved, contains a link, names an AWS service outside the finding, or misstates the
   answer. These checks catch many mistakes, not all, so AI text stays labelled "not reviewed
   by an expert" until an admin marks that finding as reviewed.

Manage the index in **Admin → Datasets** (it runs after each upload, with **Re-index** for one
or all), or with `python manage.py index-knowledge [--rebuild]`. Advisories already generated
keep the sources they were made with.

When `AI_PROVIDER` is set, the checklist questions and answers, findings and retrieved passages
for a service are sent to that provider. Names, emails, titles and notes are not.

## Security

- Passwords are hashed with scrypt. Sessions are random tokens in an HttpOnly,
  SameSite=Lax cookie (Secure and `__Host-` prefixed in production); only a hash
  of each token is stored, and logging out deletes it on the server.
- Every `/api/admin/*` route requires an admin session, checked on the server on
  every request. `/admin` redirects visitors to login and shows customers a 403 page.
- Customers can only read or change their own folders, assessments, and advisories.
  Requests for anyone else's records return 404.
- Writes need a same-origin `X-Requested-With` header, cross-origin requests and
  unknown hosts are refused, failed logins are rate limited, and every response
  carries a strict Content Security Policy.
- AI API keys stay on the server in `.env`; they are never sent to the browser or saved.

## Project layout

```
app.py                 routes, page guards, and the admin API
manage.py              account commands
index.py               Vercel entry point
models/                request validation
services/accounts.py   users, password hashing, sessions
services/storage.py    SQLite storage (postgres_storage.py for production)
services/evaluator.py  the rule engine; data/knowledge_base.json is its rule matrix
services/datasets.py   uploads and text extraction
services/knowledge.py  passages, the search index and retrieval
services/embeddings.py runs the embedding model in data/embedding/
services/explain.py    explanations for each finding and their checks
services/llm_client.py requests to Claude or Groq
services/report.py     Markdown and text export
static/pages/          one HTML file per page
static/js/, static/css/ one script per page, one stylesheet
tests/                 pytest suite
```

## Tests

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest -q
```

## Deploy

See [DEPLOYMENT.md](DEPLOYMENT.md) for Vercel with a Supabase PostgreSQL database. The schema is in `supabase/migrations/`.
