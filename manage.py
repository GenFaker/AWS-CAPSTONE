"""Account administration from the command line.

    python manage.py create-admin --email you@example.com
    python manage.py set-role --email someone@example.com --role admin
    python manage.py list-users

Uses the same database as the app: DATABASE_URL if set (in the environment or
.env), otherwise the local SQLite file.
"""
from __future__ import annotations

import argparse
import getpass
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
    args = parser.parse_args()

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
