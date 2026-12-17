# Deploy to Vercel

The app deploys as a **FastAPI** project: `index.py` exports it, `pyproject.toml`
and `.python-version` set the runtime, and `vercel.json` configures the function.
There is no separate frontend build. [Vercel's FastAPI guide](https://vercel.com/docs/frameworks/backend/fastapi)

## 1. Import the repository

1. Push this repository to GitHub. Keep `.env` and `.runtime/` out of Git (they are in `.gitignore`).
2. In Vercel choose **Add New → Project**, import the repository, select **FastAPI**,
   and leave the install, build, and output settings at their defaults.

## 2. Add a database and environment variables

Production needs PostgreSQL, because Vercel's file system is not persistent. A free
Neon database from the [Vercel Marketplace](https://vercel.com/marketplace?category=storage)
works. Use its pooled connection URL with `sslmode=require`. The app creates its
`aws_ballan` schema and tables on first start.

Under **Settings → Environment Variables → Production**, add:

| Variable | Value |
| --- | --- |
| `PUBLIC_ORIGIN` | The exact site URL, such as `https://your-project.vercel.app` (no path). |
| `DATABASE_URL` | The PostgreSQL connection URL. |
| `ADMIN_EMAIL` | The email you will log in with as admin. |
| `ADMIN_PASSWORD` | A strong password of at least 12 characters. |
| `AI_PROVIDER` | Optional: `claude` or `groq`. Leave unset for offline explanations. |
| `ANTHROPIC_API_KEY` or `GROQ_API_KEY` | Only if you set `AI_PROVIDER`. |

Vercel sets `VERCEL=1`, which turns on production mode: HTTPS-only cookies and a
check that requests use `PUBLIC_ORIGIN`'s host. Open that exact domain. Vercel's
generated per-deployment URLs will show a host error.

## 3. Check it

1. Open the site and log in at `/login` with `ADMIN_EMAIL` and `ADMIN_PASSWORD`.
   You should see **Admin** in the header.
2. In a private window, sign up as a customer, create a folder and an assessment,
   and generate an advisory. Confirm `/admin` shows "You don't have access".
3. Redeploy and confirm the records are still there.

To manage accounts from your computer against the production database, set
`DATABASE_URL` in your local `.env` and run `python manage.py list-users`.

| Symptom | Check |
| --- | --- |
| "This application host is not configured" | Open the exact domain in `PUBLIC_ORIGIN`, and redeploy after changing it. |
| Startup error in the function logs | `PUBLIC_ORIGIN` must start with `https://`; `DATABASE_URL` must be PostgreSQL; `ADMIN_PASSWORD` must be 12+ characters. |
| Admin login fails | If that email already had a customer account, `ADMIN_PASSWORD` must match its password, or run `python manage.py create-admin`. |

The optional real-database test runs with `BALLAN_TEST_DATABASE_URL` set to a
disposable PostgreSQL database: `python -m pytest tests/test_postgres_integration.py -q`.
