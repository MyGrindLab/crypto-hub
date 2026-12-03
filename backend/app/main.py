import logging
import os
from contextlib import asynccontextmanager
from typing import Annotated

import ccxt
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select, text

from app import db, exchanges, security, sync
from app.dashboard import build_dashboard
from app.db import ApiKey, AuthAttempt, AuthToken, Balance, SyncState, User

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("app")

PRODUCTION = os.getenv("APP_ENV", "development") == "production"

# Rate limits on failed logins and on sign-ups, counted in the database (shared by all workers).
WINDOW_MS = 15 * 60 * 1000
MAX_FAILURES_PER_USER = 5
MAX_FAILURES_PER_IP = 20
MAX_SIGNUPS_PER_IP = 5  # per hour


def registration_open() -> bool:
    return os.getenv("ALLOW_REGISTRATION", "true").lower() in ("1", "true", "yes")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if db.engine is None:
        db.configure()
    security.check_secret()
    yield


app = FastAPI(
    title="crypto-hub",
    lifespan=lifespan,
    # No interactive API docs in production: nothing there a user needs.
    docs_url=None if PRODUCTION else "/docs",
    redoc_url=None,
    openapi_url=None if PRODUCTION else "/openapi.json",
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")  # balances and history
    return response


# --- auth --------------------------------------------------------------------


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=256)


class PasswordIn(BaseModel):
    password: str = Field(min_length=1, max_length=256)


def _bearer(authorization: str) -> str:
    return authorization.removeprefix("Bearer ").strip()


def current_user(authorization: Annotated[str, Header()] = "") -> User:
    token = _bearer(authorization)
    with db.SessionLocal() as s, s.begin():
        row = s.get(AuthToken, security.token_hash(token)) if token else None
        if row and db.now_ms() - row.created_at > security.token_ttl_ms():
            s.delete(row)  # expired: sign in again
            row = None
        user = s.get(User, row.user_id) if row else None
    if user is None:
        raise HTTPException(401, "Not signed in")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


def _client_ip(request: Request) -> str:
    # Behind the production web server, uvicorn takes this from X-Forwarded-For, which nginx sets
    # to the connecting address (not the client-supplied header).
    return request.client.host if request.client else "unknown"


def _attempts(s, key: str, window_ms: int) -> int:
    since = db.now_ms() - window_ms
    return s.scalar(select(func.count()).where(AuthAttempt.key == key, AuthAttempt.at >= since))


def _record(*keys: str) -> None:
    """Count an attempt in its own transaction: the failing request's own one is rolled back."""
    with db.SessionLocal() as s, s.begin():
        s.add_all([AuthAttempt(key=k) for k in keys])


def _session_for(s, user: User) -> dict:
    token, hashed = security.new_token()
    s.add(AuthToken(token_hash=hashed, user_id=user.id))
    return {"token": token, "username": user.username}


@app.get("/api/health")
def health() -> dict:
    with db.engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


@app.get("/api/auth/config")
def auth_config() -> dict:
    return {"registration": registration_open()}


@app.post("/api/auth/register")
def register(body: Credentials, request: Request) -> dict:
    if not registration_open():
        raise HTTPException(403, "Sign-up is closed on this server")
    key = f"signup-ip:{_client_ip(request)}"
    with db.SessionLocal() as s:
        if _attempts(s, key, 4 * WINDOW_MS) >= MAX_SIGNUPS_PER_IP:
            raise HTTPException(429, "Too many sign-ups from this address: try again later")
    _record(key)  # every attempt counts, taken usernames included (limits name probing)
    with db.SessionLocal() as s, s.begin():
        if s.scalar(select(User).where(User.username == body.username)):
            raise HTTPException(409, "That username is taken")
        user = User(username=body.username, password_hash=security.hash_password(body.password))
        s.add(user)
        s.flush()
        return _session_for(s, user)


@app.post("/api/auth/login")
def login(body: Credentials, request: Request) -> dict:
    ip = _client_ip(request)
    # Per name *and* address: a stranger's failures can't lock the real owner out.
    user_key = f"login-user:{body.username.lower()}|{ip}"
    ip_key = f"login-ip:{ip}"
    with db.SessionLocal() as s:
        if (
            _attempts(s, user_key, WINDOW_MS) >= MAX_FAILURES_PER_USER
            or _attempts(s, ip_key, WINDOW_MS) >= MAX_FAILURES_PER_IP
        ):
            raise HTTPException(429, "Too many failed sign-ins: wait 15 minutes and try again")
    with db.SessionLocal() as s, s.begin():
        user = s.scalar(select(User).where(User.username == body.username))
        ok = security.check_password(body.password, user.password_hash if user else None)
        if ok:
            if security.needs_rehash(user.password_hash):  # stronger hashing since it was stored
                user.password_hash = security.hash_password(body.password)
            s.execute(delete(AuthAttempt).where(AuthAttempt.key == user_key))
            return _session_for(s, user)
    _record(user_key, ip_key)
    raise HTTPException(401, "Wrong username or password")


@app.post("/api/auth/logout")
def logout(authorization: Annotated[str, Header()] = "") -> dict:
    with db.SessionLocal() as s, s.begin():
        s.execute(
            delete(AuthToken).where(
                AuthToken.token_hash == security.token_hash(_bearer(authorization))
            )
        )
    return {"ok": True}


@app.get("/api/me")
def me(user: CurrentUser) -> dict:
    return {"username": user.username}


def _login_keys(user: User, request: Request) -> tuple[str, str]:
    """The same rate-limit keys a login of this user from this address uses."""
    ip = _client_ip(request)
    return f"login-user:{user.username.lower()}|{ip}", f"login-ip:{ip}"


def _verify_password(user: User, password: str, request: Request) -> None:
    """Re-checks a signed-in user's password: 429 when rate-limited, 403 (never 401, which the
    frontend treats as a logout) when wrong. Failures count towards the login limits."""
    user_key, ip_key = _login_keys(user, request)
    with db.SessionLocal() as s:  # same limits as login: a stolen token can't brute-force here
        if (
            _attempts(s, user_key, WINDOW_MS) >= MAX_FAILURES_PER_USER
            or _attempts(s, ip_key, WINDOW_MS) >= MAX_FAILURES_PER_IP
        ):
            raise HTTPException(429, "Too many wrong passwords: wait 15 minutes and try again")
        row = s.get(User, user.id)
        ok = row is not None and security.check_password(password, row.password_hash)
    if not ok:
        _record(user_key, ip_key)
        raise HTTPException(403, "Wrong password")


@app.delete("/api/me")
def delete_account(body: PasswordIn, user: CurrentUser, request: Request) -> dict:
    """Deletes the account and everything stored for it (keys, history, sessions)."""
    _verify_password(user, body.password, request)
    with sync.user_lock(user.id, wait=True), db.SessionLocal() as s, s.begin():
        row = s.get(User, user.id)  # not while its sync is writing
        if row is not None:
            s.delete(row)  # foreign keys cascade to every user-owned table
    log.info("account %s deleted", user.id)
    return {"ok": True}


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=8, max_length=256)


@app.post("/api/me/password")
def change_password(
    body: PasswordChangeIn,
    user: CurrentUser,
    request: Request,
    authorization: Annotated[str, Header()] = "",
) -> dict:
    """Changes the password and signs out every other session (this one stays signed in)."""
    _verify_password(user, body.current_password, request)
    if body.new_password == body.current_password:
        raise HTTPException(400, "New password must be different from the current one")
    keep = security.token_hash(_bearer(authorization))
    user_key, _ = _login_keys(user, request)
    with db.SessionLocal() as s, s.begin():
        row = s.get(User, user.id)
        if row is None:  # deleted since the token was checked
            raise HTTPException(401, "Not signed in")
        row.password_hash = security.hash_password(body.new_password)
        s.execute(
            delete(AuthToken).where(AuthToken.user_id == user.id, AuthToken.token_hash != keep)
        )
        s.execute(delete(AuthAttempt).where(AuthAttempt.key == user_key))  # as a login does
    log.info("password changed for user %s", user.id)
    return {"ok": True}


# --- API keys ------------------------------------------------------------------


class KeyIn(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)
    secret: str = Field(min_length=1, max_length=512)
    passphrase: str | None = Field(default=None, max_length=512)


def _exchange(name: str) -> str:
    if name not in exchanges.EXCHANGES:
        raise HTTPException(404, "Unknown exchange")
    return name


@app.get("/api/keys")
def list_keys(user: CurrentUser) -> list[dict]:
    with db.SessionLocal() as s:
        keys = {k.exchange: k for k in s.scalars(select(ApiKey).where(ApiKey.user_id == user.id))}
    return [
        {
            "exchange": name,
            "configured": name in keys,
            "key_hint": keys[name].key_hint if name in keys else None,
            "needs_passphrase": name in exchanges.NEEDS_PASSPHRASE,
        }
        for name in exchanges.EXCHANGES
    ]


@app.put("/api/keys/{name}")
def save_key(name: str, body: KeyIn, user: CurrentUser) -> dict:
    """Checks the key works and is read-only, stores it encrypted, then starts a sync."""
    name = _exchange(name)
    if name in exchanges.NEEDS_PASSPHRASE and not body.passphrase:
        raise HTTPException(422, f"{name} keys need the passphrase set when the key was created")
    client = exchanges.make_client(name, body.api_key, body.secret, body.passphrase)
    try:
        exchanges.check_key(name, client)
    except exchanges.NotReadOnly as exc:
        raise HTTPException(400, f"Not saved: {exc}") from exc
    except ccxt.BaseError as exc:
        # The exchange's own message ("invalid key", "IP not allowed", ...): no secrets in it.
        raise HTTPException(400, f"{name} rejected the key: {str(exc)[:300]}") from exc
    with db.SessionLocal() as s, s.begin():
        s.merge(
            ApiKey(
                user_id=user.id,
                exchange=name,
                api_key=security.encrypt(body.api_key),
                secret=security.encrypt(body.secret),
                passphrase=security.encrypt(body.passphrase),
                key_hint=body.api_key[-4:],
            )
        )
    sync.start_sync(user.id)
    return {"ok": True}


@app.delete("/api/keys/{name}")
def delete_key(name: str, user: CurrentUser) -> dict:
    """Removes the key and current balances; the stored history is kept."""
    name = _exchange(name)
    # No waiting for a running sync: it re-checks the key under a row lock before writing
    # (sync._sync_user), so at most this waits for that one short write transaction.
    with db.SessionLocal() as s, s.begin():
        for model in (ApiKey, Balance, SyncState):
            s.execute(delete(model).where(model.user_id == user.id, model.exchange == name))
    return {"ok": True}


# --- data ----------------------------------------------------------------------


@app.post("/api/sync")
def start_sync(user: CurrentUser) -> dict:
    sync.start_sync(user.id)
    return {"syncing": True}


@app.get("/api/sync")
def sync_status(user: CurrentUser) -> dict:
    return {"syncing": sync.is_syncing(user.id)}


@app.get("/api/dashboard")
def dashboard(user: CurrentUser) -> dict:
    return build_dashboard(user.id, syncing=sync.is_syncing(user.id))
