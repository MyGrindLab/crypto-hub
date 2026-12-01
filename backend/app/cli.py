"""One-off admin commands.

`python -m app.cli create-user <username>` creates an account (asks for the password).

`python -m app.cli import-keys <username>` copies the API keys from the environment
(infrastructure/.env, loaded only for this command) into that user's account, encrypted. Each key
gets the same check as in the UI: it must work and be read-only, otherwise it is not imported.
"""

import getpass
import os
import sys

import ccxt
from sqlalchemy import select

from app import db, exchanges, security
from app.db import ApiKey, User


def create_user(username: str) -> None:
    """For servers with sign-up closed (ALLOW_REGISTRATION=false). Asks for the password."""
    db.configure()
    password = getpass.getpass(f"Password for {username} (min 8 characters): ")
    if len(password) < 8 or password != getpass.getpass("Again: "):
        sys.exit("Passwords too short or not the same: nothing created")
    with db.SessionLocal() as s, s.begin():
        if s.scalar(select(User).where(User.username == username)):
            sys.exit(f"User {username!r} already exists")
        s.add(User(username=username, password_hash=security.hash_password(password)))
    print(f"created {username}")


def import_keys(username: str) -> None:
    db.configure()
    with db.SessionLocal() as s, s.begin():
        user = s.scalar(select(User).where(User.username == username))
        if user is None:
            sys.exit(f"No user {username!r}: sign up in the UI first")
        for name, (key_env, secret_env, pass_env) in exchanges.ENV_CREDENTIALS.items():
            key, secret = os.getenv(key_env), os.getenv(secret_env)
            if not key or not secret:
                continue
            passphrase = os.getenv(pass_env) if pass_env else None
            try:
                exchanges.check_key(name, exchanges.make_client(name, key, secret, passphrase))
            except (exchanges.NotReadOnly, ccxt.BaseError) as exc:
                print(f"{name}: NOT imported: {str(exc)[:300]}")
                continue
            s.merge(
                ApiKey(
                    user_id=user.id,
                    exchange=name,
                    api_key=security.encrypt(key),
                    secret=security.encrypt(secret),
                    passphrase=security.encrypt(passphrase),
                    key_hint=key[-4:],
                )
            )
            print(f"{name}: imported for {username}")


COMMANDS = {"import-keys": import_keys, "create-user": create_user}

if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in COMMANDS:
        sys.exit("usage: python -m app.cli {import-keys|create-user} <username>")
    COMMANDS[sys.argv[1]](sys.argv[2])
