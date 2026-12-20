"""Account administration from the command line.

    python manage.py create-admin --email you@example.com
    python manage.py set-role --email someone@example.com --role admin
    python manage.py list-users
    python manage.py copy-datasets --from .runtime/assessments/aegis.sqlite3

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
    args = parser.parse_args()

    if args.command == "copy-datasets":
        copy_datasets(Path(args.source))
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
