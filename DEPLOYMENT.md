# Deploy AWS BALLAN ADVISORY to Vercel

Deploy the browser app as a **FastAPI** project. `index.py` exports the app,
`pyproject.toml` and `.python-version` specify its Python runtime, and
`vercel.json` configures the function. Vercel serves the existing frontend through
FastAPI, so there is no separate frontend build. [Vercel's FastAPI guide](https://vercel.com/docs/frameworks/backend/fastapi)

## 1. Publish the web source and import it

1. Commit and push the web app to the Git branch you want Vercel to deploy. Run
   `git status --short` from the web repository root to check for local changes.
   The branch should contain `index.py`, `vercel.json`, `pyproject.toml`,
   `.python-version`, `.vercelignore`, the runtime dependency files, and the updated
   `app.py`, `services/`, `models/`, `static/`, and `data/knowledge_base.json`.
   Keep real credentials and local databases out of Git.
2. In the Vercel dashboard, choose **Add New → Project** and import the Git
   repository. When the repository contains this README at its root, leave
   **Root Directory** at its default. Choose `web-app` only if your Git repository
   actually contains the web app inside a `web-app/` directory.
3. Select **FastAPI** and leave **Install Command**, **Build Command**, and
   **Output Directory** at their defaults. The deployment uses Python 3.12.

See [Vercel's Git deployment guide](https://vercel.com/docs/git) and
[Python runtime documentation](https://vercel.com/docs/functions/runtimes/python).

## 2. Connect PostgreSQL and add Production variables

Create or connect a managed PostgreSQL database. You can use a provider such as
Neon through the [Vercel Marketplace](https://vercel.com/docs/postgres). Use the
provider's pooled URL if available, with TLS enabled (`sslmode=require`). The
database role must be allowed to create the `aws_ballan` schema and its tables.
The app creates them when it starts.

Under **Project → Settings → Environment Variables**, add these values to
**Production**. Use the database provider's connection URL for `DATABASE_URL`
even if the integration exposes it under a different variable name.

| Variable | What to set |
| --- | --- |
| `BALLAN_DEPLOYMENT` | `online` |
| `BALLAN_PUBLIC_ORIGIN` | The exact URL people will use, such as `https://your-project.vercel.app`. Include `https://` and omit the path. |
| `DATABASE_URL` | The PostgreSQL connection URL with TLS enabled. |
| `BALLAN_ADMIN_USER` | The workspace login name. Use a name without `:`. |
| `BALLAN_ADMIN_PASSWORD` | A strong random workspace password of at least 16 characters. |
| `BALLAN_SESSION_SECRET` | A separate random value of at least 32 characters. Keep it stable across deployments. |

[`.env.example`](.env.example) lists the same variables with placeholders. To
generate a value for the session secret locally, run
`python -c "import secrets; print(secrets.token_urlsafe(48))"`.

If the production domain isn't assigned yet, create the project, copy its domain
from **Settings → Domains**, set `BALLAN_PUBLIC_ORIGIN`, then redeploy. Open the
configured domain directly. The app accepts a single hostname per deployment,
so Vercel's generated deployment URL may show a host error. For a custom
domain, set that domain as the origin and redeploy. Give any Preview environment
its own exact origin and disposable database. [Vercel environment variables](https://vercel.com/docs/environment-variables/managing-environment-variables)

## 3. Verify the deployment

1. Open the configured URL. The browser prompts for `BALLAN_ADMIN_USER` and
   `BALLAN_ADMIN_PASSWORD`. Check that the planner and Assessment page load.
2. Create a disposable folder and assessment, save an advisory, and reload the
   page. Reopen the file and check the saved advisory and charts.
3. Redeploy and confirm the same record still opens. This checks persistence
   across deployments. Cleanup can be done by deleting the disposable folder.

Online mode uses one password-protected workspace. Everyone with its login can
view, edit, and delete the same records. Existing local SQLite records aren't
imported automatically. Offline explanations work without extra configuration.
For Claude or Groq, enter the provider key in **Settings → AI explanations**.
The key remains in the browser session and is sent to the server for provider
requests. It is not stored in PostgreSQL.

| Symptom | What to check |
| --- | --- |
| Build fails or Vercel can't detect FastAPI | Confirm the selected root contains `index.py` and `pyproject.toml` in the Git revision Vercel is building. |
| `403` or “This application host is not configured.” | Open the exact domain in `BALLAN_PUBLIC_ORIGIN`. Redeploy after changing the variable. |
| `401` or the login prompt repeats | Use the workspace credentials from the deployed environment. They are separate from your Vercel account. |
| Startup or storage error | Check the function logs, the six environment variables, PostgreSQL connectivity, and the database role's schema permissions. |

The local suite tests the app's online configuration and login using a substitute
store. To run the optional real storage test, set `BALLAN_TEST_DATABASE_URL` to a
disposable PostgreSQL database, install the dev requirements, and run
`python -m pytest tests/test_postgres_integration.py -q`. The live Vercel build and
deployed persistence still need the checks above.
