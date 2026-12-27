# Deploy to Vercel with a Supabase database

This guide takes the site from your computer to a live address. Nothing here is
done for you automatically: you create the Supabase project and the Vercel project
yourself, then paste a few values in.

## How the pieces fit

- **Vercel** runs the website: the Python (FastAPI) server in `index.py` and the pages in `static/`.
  There is no separate frontend build.
- **Supabase** is only the **database** (PostgreSQL). The website's server connects to it with
  one secret connection string, `DATABASE_URL`, which lives only in Vercel.
- **Logins stay the app's own** (scrypt password hashes and server-side sessions), so you do not
  use Supabase Auth, and the browser never talks to Supabase. That is why you do **not** need
  Supabase's project URL or publishable key anywhere: there is no Supabase code in the browser.
- **Row Level Security (RLS)** is switched on for every table with no policies, and Supabase's
  browser roles get no access. Even if someone finds your Supabase project, its public Data API
  returns nothing. The website's server is unaffected because it connects as the database owner.

## 1. Create the Supabase project

1. Sign in at [supabase.com](https://supabase.com) and choose **New project**.
2. Give it a name, choose a **database password**, and **save that password somewhere safe**
   (a password manager). You need it in step 3. Avoid `@`, `:`, `/`, `?` and `#` in it: they
   break connection strings.
3. Pick the **region** closest to your users, and wait until the project shows as ready.

## 2. Create the tables

1. In the Supabase dashboard, open **SQL Editor** in the left sidebar and click **New query**.
2. Open `supabase/migrations/20261220000000_aws_web_advisory.sql` from this repository, copy all
   of it, paste it into the editor and click **Run**. You should see "Success. No rows returned".
3. Optional check: open **Table Editor**, switch the schema dropdown to `aws_ballan`, and you
   should see six tables: `users`, `sessions`, `folders`, `assessments`, `reports`, `datasets`.
   Each shows an RLS badge.

4. Do the same with `supabase/migrations/20261227000000_knowledge_index.sql`, which adds
   `knowledge_sources` and `knowledge_passages` for the dataset search index.

Both files never delete anything and are safe to run again. (The app
also creates the same tables itself on first start, so if you skip this step it still works.
Running them yourself lets you see exactly what is created.)

## 3. Get the database connection string

1. In Supabase, click **Connect** at the top of the project page.
2. Choose **Transaction pooler** (port **6543**). Vercel runs many short-lived functions, and
   this is the pooler meant for that. The app already turns off prepared statements, which
   this pooler does not support.
3. Copy the string. It looks like:

   ```
   postgresql://postgres.abcdefghijklmnop:[YOUR-PASSWORD]@aws-0-us-east-1.pooler.supabase.com:6543/postgres
   ```

4. Replace `[YOUR-PASSWORD]` (including the brackets) with the database password from step 1.
   This full string is your `DATABASE_URL`. Treat it like a password: never put it in a file
   you commit, in frontend code, or in a chat.

## 4. Optional: copy your dataset into Supabase

Your test users and assessments stay local; the live site starts with no accounts except the
admin you set in step 6. To bring your uploaded knowledge dataset across:

1. On your computer, add this line to your local `.env` file (not `.env.example`):
   `DATABASE_URL=` followed by the connection string from step 3.
2. In the project folder run:

   ```powershell
   .venv\Scripts\python.exe manage.py copy-datasets
   ```

   It prints how many datasets it copied. Your local SQLite file is only read, never changed,
   and running it twice does not create duplicates.
3. **Remove the `DATABASE_URL` line from your local `.env` afterwards**, or your local site will
   use the live database.

## 5. Put the code on GitHub

Push this repository to GitHub. `.gitignore` keeps `.env`, `.runtime/` (your local database)
and SQLite files out of Git. Before pushing, check that `git status` does not list `.env`.

## 6. Create the Vercel project

1. Sign in at [vercel.com](https://vercel.com), choose **Add New → Project**, and import the
   GitHub repository.
2. **Framework Preset:** choose **FastAPI** (Vercel usually detects it). Leave the root
   directory, install command, build command and output directory at their defaults.
   `pyproject.toml` lists the Python packages, `.python-version` picks Python 3.12, and
   `vercel.json` sets the function time limit.
3. Before clicking Deploy, open **Environment Variables** and add these for **Production**:

   | Name | Value |
   | --- | --- |
   | `DATABASE_URL` | The full connection string from step 3. |
   | `PUBLIC_ORIGIN` | Your site's exact address, such as `https://your-project.vercel.app` (no trailing slash, no path). If you do not know it yet, see the note below. |
   | `ADMIN_EMAIL` | The email you will log in with as admin on the live site. |
   | `ADMIN_PASSWORD` | A **new, strong** password, at least 12 characters. Do not reuse your local test password. |
   | `AI_PROVIDER` | Optional: `claude` or `groq`. Leave it out for offline explanations. When set, checklist questions and answers, findings and matching dataset passages are sent to that provider. |
   | `ANTHROPIC_API_KEY` or `GROQ_API_KEY` | Only if you set `AI_PROVIDER`. |

   Note on `PUBLIC_ORIGIN`: Vercel shows your production address (for example
   `https://your-project.vercel.app`) after the first deploy. If you did not know it yet, deploy
   once, then set `PUBLIC_ORIGIN` under **Settings → Environment Variables** and redeploy
   (**Deployments → … → Redeploy**). The site refuses to start without it, by design.
4. Optional, for speed: under **Settings → Functions → Function Region**, pick the region
   closest to your Supabase region.
5. Click **Deploy**.

## 7. Test the live site

Open the exact `PUBLIC_ORIGIN` address (not the long per-deployment URL; that one shows a host
error by design) and check:

1. **Admin:** log in at `/login` with `ADMIN_EMAIL` and `ADMIN_PASSWORD`, open the settings
   (gear) menu → **Admin dashboard**, re-enter your password on the lock card, and confirm the dashboard opens.
   If you copied the dataset, it appears under **Datasets**. Click **Re-index all datasets** once so
   new advisories can search it. Later uploads are indexed on their own.
2. **Customer:** in a private window, sign up as a new customer, create a folder and an
   assessment, answer the steps and generate an advisory. Edit and delete something.
3. **Access control:** as the customer, open `/admin`: you should see "You don't have access to this page".
4. **Data survives:** redeploy, then confirm the folder and advisory are still there.
5. **Database is locked to the server:** in Supabase, **Table Editor → aws_ballan → users**
   shows the rows (you are the owner there), while the public Data API has no access to them.

To manage accounts against the live database from your computer, temporarily set
`DATABASE_URL` in your local `.env` and run `.venv\Scripts\python.exe manage.py list-users`
(then remove it again).

## Troubleshooting

| What you see | What to check |
| --- | --- |
| "This application host is not configured" | Open the exact address in `PUBLIC_ORIGIN`. After changing a variable, redeploy. |
| Deployment fails or the site shows a 500 error on first load | In Vercel open **Deployments → the deployment → Functions / Logs**. The message names the problem: `PUBLIC_ORIGIN` must start with `https://`, `DATABASE_URL` must start with `postgresql://`, and `ADMIN_PASSWORD` must be 12+ characters. |
| "The online workspace could not complete this operation" | The database connection failed. Recheck `DATABASE_URL`: the password replaced `[YOUR-PASSWORD]` with no brackets, it uses the **Transaction pooler** string on port **6543**, and the Supabase project is not paused (free projects pause after a week without use; **Restore** it in the dashboard). |
| `password authentication failed` in the logs | The database password in `DATABASE_URL` is wrong. Reset it under Supabase **Project Settings → Database**, update the variable in Vercel, and redeploy. |
| `prepared statement ... already exists` | You are on an old copy of the code. This version turns prepared statements off; redeploy from the latest commit. |
| Admin login fails | If that email already had a customer account, `ADMIN_PASSWORD` must match its password; otherwise use another email or run `manage.py create-admin` against the live database. |
| PDF datasets show no text | Redeploy from the latest commit, which adds the PDF library (`pypdf`) to `pyproject.toml`. |
| "AI text was not used because…" on a finding | The AI's answer failed a grounding check, so the text comes from the rules and datasets. **Try again** asks once more. |
| Findings show no dataset sources | In **Admin → Datasets**, check the dataset is Active and has passages under **Knowledge index**; use **Re-index** if not, then generate a new advisory. |
| Uploads fail with "too large" | Dataset files are limited to 4 MB (Vercel caps request bodies at 4.5 MB). |

The optional real-database test runs against a disposable PostgreSQL database only (never the
live one): set `BALLAN_TEST_DATABASE_URL` and run
`.venv\Scripts\python.exe -m pytest tests/test_postgres_integration.py -q`.
