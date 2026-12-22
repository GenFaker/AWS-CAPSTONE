"""Vercel entry point. Production settings come from the project's environment variables.

If the app cannot start (a missing or wrong environment variable, or a database it cannot
reach), Vercel would only show "500 FUNCTION_INVOCATION_FAILED". Instead, a small stand-in
app answers every request with a 503 page naming the setting to fix, and the full reason
goes to the function logs. Secrets are never shown: the database password is redacted.
"""
import os
import traceback
from urllib.parse import urlsplit

from fastapi import FastAPI
from fastapi.responses import HTMLResponse

from app import create_app
from services.config import load_dotenv

# What a database error usually means, matched on the driver's message.
_DATABASE_HINTS = [
    ("password authentication failed", "The database password in DATABASE_URL is wrong. Reset it in Supabase "
     "(Project Settings, Database), put it in place of [YOUR-PASSWORD] with no brackets, and redeploy."),
    ("tenant or user not found", "The user name in DATABASE_URL does not match the pooler. Copy the Transaction pooler "
     "string again from Supabase's Connect button: its user looks like postgres.yourprojectref."),
    ("failed to resolve host", "The host in DATABASE_URL cannot be found. Copy the Transaction pooler string "
     "again from Supabase's Connect button."),
    ("invalid dsn", "DATABASE_URL is not a valid connection string. Paste the Transaction pooler string again, with your "
     "password in place of [YOUR-PASSWORD] and no brackets or spaces left."),
    ("invalid integer value", "DATABASE_URL is not a valid connection string. If your database password contains @ : / ? or #, "
     "reset it in Supabase to one without those characters."),
    ("could not translate host name", "The host in DATABASE_URL cannot be found. Copy the Transaction pooler string "
     "again from Supabase's Connect button."),
    ("network is unreachable", "DATABASE_URL points at Supabase's direct connection, which Vercel cannot reach. Use the "
     "Transaction pooler string (host ...pooler.supabase.com, port 6543)."),
    ("timeout", "The database did not answer in time. Check the Supabase project is not paused (Restore it in the "
     "dashboard) and that DATABASE_URL is the Transaction pooler string on port 6543."),
    ("timed out", "The database did not answer in time. Check the Supabase project is not paused (Restore it in the "
     "dashboard) and that DATABASE_URL is the Transaction pooler string on port 6543."),
]


def _redact(text: str) -> str:
    url = os.environ.get("DATABASE_URL", "")
    try:
        password = urlsplit(url).password if url.startswith(("postgres://", "postgresql://")) else None
    except ValueError:  # An unparseable URL, such as one with [YOUR-PASSWORD] brackets left in.
        password = None
    if url and password is None and "@" in url and ":" in url.split("@", 1)[0]:
        password = url.split("@", 1)[0].rsplit(":", 1)[1]  # Best effort: hide the text before the @.
    for secret in filter(None, [url, password, os.environ.get("ADMIN_PASSWORD")]):
        text = text.replace(secret, "[redacted]")
    return text


def _explain(error: Exception) -> str:
    url = os.environ.get("DATABASE_URL", "")
    if "[" in url or "]" in url:
        return ("DATABASE_URL still contains square brackets. Replace [YOUR-PASSWORD], brackets included, with your "
                "Supabase database password, then redeploy.")
    if isinstance(error, RuntimeError) and not error.__cause__:
        return str(error)  # The app's own configuration messages, written to be shown.
    chain = []
    current: BaseException | None = error
    while current is not None:
        chain.append(str(current).lower())
        current = current.__cause__ or current.__context__
    reason = " ".join(chain)
    for needle, hint in _DATABASE_HINTS:
        if needle in reason:
            return hint
    if "database" in reason or "workspace" in reason or "connection" in reason:
        return ("The database could not be reached. Check DATABASE_URL is Supabase's Transaction pooler string "
                "(port 6543) with your database password, then redeploy. The function logs show the details.")
    return "The app could not start. Open the function logs in Vercel for the details."


def _startup_failed(error: Exception) -> FastAPI:
    print("AWS Web Advisory could not start:\n" + _redact("".join(traceback.format_exception(error))), flush=True)
    message = _explain(error).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    page = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Setup needed</title>
<meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;min-height:100vh;display:grid;place-items:center;background:#05080a;color:#d8e6e2;font:16px/1.6 system-ui,sans-serif">
<main style="max-width:560px;padding:32px"><p style="color:#22d3ee;font:600 12px monospace;letter-spacing:.08em">// SETUP NEEDED</p>
<h1 style="margin:0 0 12px">The site is deployed but cannot start yet</h1>
<p style="color:#8fa8a2">{message}</p>
<p style="color:#8fa8a2;font-size:14px">After changing an environment variable in Vercel, redeploy for it to take effect.</p></main></body></html>"""
    fallback = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @fallback.api_route("/{path:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE"])
    async def setup_needed(path: str):
        return HTMLResponse(page, status_code=503, headers={"Cache-Control": "no-store"})

    return fallback


load_dotenv()
try:
    app = create_app()
except Exception as startup_error:  # noqa: BLE001 - any startup failure gets the setup page.
    app = _startup_failed(startup_error)
