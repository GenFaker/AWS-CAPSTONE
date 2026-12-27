"""Account administration from the command line.

    python manage.py create-admin --email you@example.com
    python manage.py set-role --email someone@example.com --role admin
    python manage.py list-users
    python manage.py copy-datasets --from .runtime/assessments/aegis.sqlite3
    python manage.py index-knowledge [--rebuild]
    python manage.py check-database

Uses the same database as the app: DATABASE_URL if set (in the environment or
.env), otherwise the local SQLite file.
"""
from __future__ import annotations

import argparse
import getpass
from pathlib import Path
import sqlite3
import sys

from models.accounts import clean_email
from services.accounts import Accounts
from services.config import Settings, load_dotenv
from services.datasets import Datasets
from services.storage import PersistentWorkspace, StorageConflict


def open_accounts() -> Accounts:
    settings = Settings.from_environment()
    if settings.database_url:
        from services.postgres_storage import PostgresWorkspace
        return Accounts(PostgresWorkspace(settings.database_url))
    return Accounts(PersistentWorkspace(settings.data_dir))


def find(accounts: Accounts, email: str) -> dict | None:
    return next((user for user in accounts.list_users() if user["email"] == email), None)


def ask_password() -> str:
    while True:
        password = getpass.getpass("Password (8+ characters): ")
        if len(password) < 8:
            print("Use at least 8 characters.")
        elif password != getpass.getpass("Repeat password: "):
            print("Passwords do not match.")
        else:
            return password


DATASET_COLUMNS = ("id", "name", "filename", "content_type", "size", "sha256", "description",
                   "text_content", "extraction", "active", "created_at", "data")


def copy_datasets(source: Path) -> None:
    """Copy uploaded datasets from a local SQLite file into the DATABASE_URL database.

    The SQLite file is opened read-only and never changed. Datasets already in the target
    (same id) are skipped, so the command is safe to run again. Uploader links are not
    copied, because accounts are not copied.
    """
    settings = Settings.from_environment()
    if not settings.database_url:
        sys.exit("Set DATABASE_URL (in .env or the environment) to the Supabase connection string first.")
    if not source.is_file():
        sys.exit(f"No SQLite file at {source}.")
    from services.postgres_storage import PostgresWorkspace
    target = PostgresWorkspace(settings.database_url)  # Creates the schema if it is missing.
    local = sqlite3.connect(f"file:{source.resolve().as_posix()}?mode=ro", uri=True)
    local.row_factory = sqlite3.Row
    try:
        rows = local.execute(f"SELECT {','.join(DATASET_COLUMNS)} FROM datasets ORDER BY created_at, id").fetchall()
    finally:
        local.close()
    copied = skipped = 0
    with target._transaction(write=True) as connection:
        for row in rows:
            if connection.execute("SELECT 1 FROM datasets WHERE id=?", (row["id"],)).fetchone():
                skipped += 1
                continue
            values = [bytes(row[column]) if column == "data" else row[column] for column in DATASET_COLUMNS]
            connection.execute(f"INSERT INTO datasets({','.join(DATASET_COLUMNS)},uploaded_by) "
                               f"VALUES({','.join('?' * len(DATASET_COLUMNS))},NULL)", values)
            copied += 1
    print(f"Copied {copied} dataset(s); {skipped} were already there.")


def index_knowledge(rebuild: bool) -> None:
    """Index new datasets for the AI explanations, or rebuild the whole index."""
    from services.evaluator import KnowledgeBase
    from services.knowledge import BUILT_IN, KnowledgeIndex
    index = KnowledgeIndex(open_accounts().workspace, KnowledgeBase())
    index.refresh(seconds=float("inf"), force="all" if rebuild else None)
    names = {row["id"]: row["name"] for row in Datasets(index.workspace).list()}
    for source, state in index.status().items():
        name = "Built-in rule matrix" if source == BUILT_IN else names[source]
        print(f"{name}: {state['passages']} passages indexed, {state['skipped']} skipped (other clouds, duplicates or unreadable).")


def check_database() -> None:
    """Check DATABASE_URL and try to connect, without ever printing the password."""
    import os
    from urllib.parse import unquote, urlsplit
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        sys.exit("DATABASE_URL is not set. Add it to your local .env file first (remove it again afterwards).")
    problems = []
    if url != os.environ.get("DATABASE_URL", ""):
        problems.append("It has spaces or line breaks at the start or end. Remove them in Vercel too.")
    if url[:1] in "'\"" or url[-1:] in "'\"":
        problems.append("It is wrapped in quotes. Paste it without quotes.")
    if "[" in url or "]" in url:
        problems.append("It still contains [ or ]. Replace [YOUR-PASSWORD], brackets included, with the password.")
    try:
        parts = urlsplit(url.strip("'\""))
        user, password, host, port = parts.username or "", parts.password or "", parts.hostname or "", parts.port
    except ValueError as error:
        sys.exit("\n".join(problems + [f"The connection string cannot be read ({error}). "
                                       "If the password has @ : / ? # [ ] or %, reset it to letters and numbers only."]))
    print(f"user: {user}\nhost: {host}\nport: {port}\npassword: {len(unquote(password))} characters (not shown)")
    if url.count("@") > 1:
        problems.append("It contains more than one @. The password probably has an @: reset it to letters and numbers only.")
    if "pooler.supabase.com" in host and not user.startswith("postgres."):
        problems.append("The pooler needs the user postgres.<your-project-ref>, as in Supabase's Connect panel.")
    if host.startswith("db.") and host.endswith(".supabase.co"):
        problems.append("This is the direct connection, which Vercel cannot reach. Use the Transaction pooler string.")
    if "pooler.supabase.com" in host and port != 6543:
        problems.append("Use the Transaction pooler port 6543.")
    for problem in problems:
        print("PROBLEM:", problem)
    import psycopg
    try:
        with psycopg.connect(url.strip("'\""), prepare_threshold=None, connect_timeout=10) as connection:
            connection.execute("SELECT 1")
    except Exception as error:  # noqa: BLE001 - report any failure, without the password.
        message = str(error).replace(password, "[hidden]") if password else str(error)
        sys.exit(f"Connection FAILED: {message.strip()}")
    print("Connection OK. Paste this exact value into Vercel's DATABASE_URL (Production), then redeploy.")


def main() -> None:
    load_dotenv()
    parser = argparse.ArgumentParser(description="Manage AWS Web Advisory accounts.")
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create-admin", help="Create an admin account, or promote an existing one.")
    create.add_argument("--email", required=True)
    create.add_argument("--name", default="Administrator")
    role = commands.add_parser("set-role", help="Change an account's role.")
    role.add_argument("--email", required=True)
    role.add_argument("--role", choices=["customer", "admin"], required=True)
    commands.add_parser("list-users", help="List every account.")
    datasets = commands.add_parser("copy-datasets", help="Copy datasets from a local SQLite file into DATABASE_URL.")
    datasets.add_argument("--from", dest="source", default=".runtime/assessments/aegis.sqlite3")
    index = commands.add_parser("index-knowledge", help="Index new datasets for the AI explanations.")
    index.add_argument("--rebuild", action="store_true", help="Index everything again from scratch.")
    commands.add_parser("check-database", help="Check DATABASE_URL and test the connection.")
    args = parser.parse_args()

    if args.command == "check-database":
        check_database()
        return
    if args.command == "copy-datasets":
        copy_datasets(Path(args.source))
        return

    if args.command == "index-knowledge":
        index_knowledge(args.rebuild)
        return

    accounts = open_accounts()
    if args.command == "list-users":
        for user in accounts.list_users():
            print(f"{user['role']:<9} {user['email']:<40} {user['name']}")
        return

    try:
        email = clean_email(args.email)
    except ValueError as error:
        sys.exit(str(error))
    user = find(accounts, email)

    if args.command == "create-admin":
        if user:
            accounts.update_user(user["id"], role="admin")
            print(f"{email} is now an admin.")
        else:
            accounts.create_user(email, args.name.strip() or "Administrator", ask_password(), role="admin")
            print(f"Admin account {email} created.")
        admin = find(accounts, email)
        claimed = accounts.workspace.claim_unowned_folders(admin["id"])
        if claimed:
            print(f"Assigned {claimed} folder(s) from before accounts existed to {email}.")
        return

    if user is None:
        sys.exit(f"No account uses {email}.")
    try:
        accounts.update_user(user["id"], role=args.role)
    except StorageConflict as error:
        sys.exit(str(error))
    print(f"{email} is now a {args.role}.")


if __name__ == "__main__":
    main()
