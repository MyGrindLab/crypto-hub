"""Auth hardening, fail-closed key checks, the sync lock and the background worker."""

import threading

import ccxt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import cli, db, exchanges, main, security, sync, worker
from app.db import ApiKey, AuthToken, Balance, Snapshot, SyncState, Transaction, User
from tests.test_dashboard import BUY, NOW, FakeExchange, new_user

PASSWORD = "correct horse"


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(sync, "start_sync", lambda uid: None)
    return TestClient(main.app)


def signup(api, name="alice"):
    res = api.post("/api/auth/register", json={"username": name, "password": PASSWORD})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['token']}"}


def login(api, password=PASSWORD, name="alice"):
    return api.post("/api/auth/login", json={"username": name, "password": password})


# --- passwords and sessions ---------------------------------------------------


def test_old_password_hashes_still_work_and_are_upgraded_on_login(api, monkeypatch):
    monkeypatch.setattr(security, "SCRYPT_N", security.LEGACY_N)
    legacy = security.hash_password(PASSWORD).split("$")
    with db.SessionLocal() as s, s.begin():  # the format before N was stored: scrypt$salt$hash
        s.add(User(username="alice", password_hash=f"scrypt${legacy[2]}${legacy[3]}"))
    monkeypatch.setattr(security, "SCRYPT_N", 2**11)
    assert login(api).status_code == 200
    with db.SessionLocal() as s:
        stored = s.scalar(select(User.password_hash))
    assert stored.startswith("scrypt$2048$") and security.check_password(PASSWORD, stored)


def test_unknown_user_costs_a_hash_too(monkeypatch):
    calls = []
    monkeypatch.setattr(security, "_scrypt", lambda *a: calls.append(a) or b"")
    assert not security.check_password("whatever", None)
    assert len(calls) == 1  # no fast path that tells "no such user" apart from "wrong password"


def test_sessions_expire(api, monkeypatch):
    headers = signup(api)
    assert api.get("/api/me", headers=headers).status_code == 200
    monkeypatch.setenv("TOKEN_TTL_DAYS", "0")
    assert api.get("/api/me", headers=headers).status_code == 401
    with db.SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(AuthToken)) == 0  # deleted on sight


def test_failed_logins_are_rate_limited_per_username(api):
    signup(api)
    for _ in range(main.MAX_FAILURES_PER_USER):
        assert login(api, "wrong password").status_code == 401
    assert login(api).status_code == 429  # even the right password waits out the window
    assert login(api, name="bob").status_code == 401  # other names aren't locked


def test_a_strangers_failures_dont_lock_the_owner_out(api):
    signup(api)
    for _ in range(main.MAX_FAILURES_PER_USER):
        res = api.post(
            "/api/auth/login",
            json={"username": "alice", "password": "wrong password"},
            headers={"X-Forwarded-For": "203.0.113.9"},
        )
        assert res.status_code == 401
    with db.SessionLocal() as s, s.begin():  # as if from the attacker's own address
        s.execute(db.AuthAttempt.__table__.update().values(key="login-user:alice|203.0.113.9"))
    assert login(api).status_code == 200


def test_a_successful_login_clears_the_username_failures(api):
    signup(api)
    for _ in range(main.MAX_FAILURES_PER_USER - 1):
        login(api, "wrong password")
    assert login(api).status_code == 200
    assert login(api, "wrong password").status_code == 401  # counting starts again


def test_signups_are_rate_limited_per_address(api):
    for i in range(main.MAX_SIGNUPS_PER_IP):
        signup(api, f"user{i}")
    res = api.post("/api/auth/register", json={"username": "onemore", "password": PASSWORD})
    assert res.status_code == 429


def test_registration_can_be_closed(api, monkeypatch):
    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    assert api.get("/api/auth/config").json() == {"registration": False}
    res = api.post("/api/auth/register", json={"username": "alice", "password": PASSWORD})
    assert res.status_code == 403


def test_account_deletion_needs_the_password_and_removes_everything(api):
    headers = signup(api)
    with db.SessionLocal() as s:
        uid = s.scalar(select(User.id))
    sync.sync_user(uid, {"okx": FakeExchange([BUY])}, NOW)

    wrong = api.request("DELETE", "/api/me", json={"password": "nope"}, headers=headers)
    assert wrong.status_code == 403
    ok = api.request("DELETE", "/api/me", json={"password": PASSWORD}, headers=headers)
    assert ok.status_code == 200
    with db.SessionLocal() as s:
        for model in (User, AuthToken, Transaction, Snapshot):
            assert s.scalar(select(func.count()).select_from(model)) == 0
    assert api.get("/api/me", headers=headers).status_code == 401


def test_account_deletion_password_guesses_are_rate_limited(api):
    headers = signup(api)
    for _ in range(main.MAX_FAILURES_PER_USER):
        res = api.request("DELETE", "/api/me", json={"password": "nope"}, headers=headers)
        assert res.status_code == 403
    res = api.request("DELETE", "/api/me", json={"password": PASSWORD}, headers=headers)
    assert res.status_code == 429


NEW_PASSWORD = "brand new pass"


def change(api, headers, current=PASSWORD, new=NEW_PASSWORD):
    body = {"current_password": current, "new_password": new}
    return api.post("/api/me/password", json=body, headers=headers)


def test_changing_the_password_switches_which_one_logs_in(api):
    headers = signup(api)
    res = change(api, headers)
    assert res.status_code == 200 and res.json() == {"ok": True}
    assert login(api, NEW_PASSWORD).status_code == 200
    assert login(api, PASSWORD).status_code == 401


def test_a_wrong_current_password_is_403_and_keeps_the_session(api):
    headers = signup(api)
    assert change(api, headers, current="not the one").status_code == 403
    assert api.get("/api/me", headers=headers).status_code == 200
    assert login(api).status_code == 200  # nothing changed


def test_a_short_new_password_is_rejected(api):
    headers = signup(api)
    assert change(api, headers, new="short").status_code == 422
    assert login(api).status_code == 200


def test_an_empty_current_password_is_rejected(api):
    headers = signup(api)
    assert change(api, headers, current="").status_code == 422


def test_the_same_new_password_is_400(api):
    headers = signup(api)
    assert change(api, headers, new=PASSWORD).status_code == 400
    assert login(api).status_code == 200


def test_changing_the_password_needs_a_session(api):
    signup(api)
    assert change(api, {}).status_code == 401
    assert change(api, {"Authorization": "Bearer bogus"}).status_code == 401
    assert login(api).status_code == 200


def test_changing_the_password_signs_out_the_other_sessions_only(api):
    first = signup(api)
    token = login(api).json()["token"]
    second = {"Authorization": f"Bearer {token}"}
    assert change(api, first).status_code == 200
    assert api.get("/api/me", headers=second).status_code == 401
    assert api.get("/api/me", headers=first).status_code == 200
    with db.SessionLocal() as s:
        assert s.scalar(select(func.count()).select_from(AuthToken)) == 1


def test_other_users_sessions_survive_a_password_change(api):
    headers = signup(api)
    bob = signup(api, "bob")
    assert change(api, headers).status_code == 200
    assert api.get("/api/me", headers=bob).status_code == 200


def test_password_change_guesses_are_rate_limited(api):
    headers = signup(api)
    for _ in range(main.MAX_FAILURES_PER_USER):
        assert change(api, headers, current="nope nope").status_code == 403
    assert change(api, headers).status_code == 429  # even with the right password
    assert login(api, PASSWORD).status_code == 429
    with db.SessionLocal() as s:
        stored = s.scalar(select(User.password_hash))
    assert security.check_password(PASSWORD, stored)  # unchanged


def test_a_password_change_clears_the_login_failures(api):
    headers = signup(api)
    for _ in range(main.MAX_FAILURES_PER_USER - 1):
        login(api, "wrong password")
    assert change(api, headers).status_code == 200
    with db.SessionLocal() as s:
        left = s.scalar(
            select(func.count())
            .select_from(db.AuthAttempt)
            .where(db.AuthAttempt.key.like("login-user:%"))
        )
    assert left == 0
    assert login(api, "wrong password").status_code == 401  # counting starts again


def test_a_changed_password_is_what_account_deletion_checks(api):
    headers = signup(api)
    assert change(api, headers).status_code == 200
    old = api.request("DELETE", "/api/me", json={"password": PASSWORD}, headers=headers)
    assert old.status_code == 403
    new = api.request("DELETE", "/api/me", json={"password": NEW_PASSWORD}, headers=headers)
    assert new.status_code == 200


def test_api_responses_carry_security_headers(api):
    res = api.get("/api/health")
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["x-frame-options"] == "DENY"


# --- read-only check fails closed ---------------------------------------------


class Answers(FakeExchange):
    """A fake whose permission endpoints return exactly what a test says."""

    def __init__(self, binance=None, okx=None, bybit=None):
        super().__init__()
        self.answers = {"binance": binance, "okx": okx, "bybit": bybit}

    def sapi_get_account_apirestrictions(self):
        return self.answers["binance"]

    def private_get_account_config(self):
        return self.answers["okx"]

    def private_get_v5_user_query_api(self):
        return self.answers["bybit"]


@pytest.mark.parametrize(
    ("name", "answer", "refused"),
    [
        ("binance", {}, [exchanges.UNVERIFIED]),
        ("binance", {"enableReading": False}, [exchanges.UNVERIFIED]),
        ("binance", {"enableReading": True, "enableSomethingNew": True}, ["enableSomethingNew"]),
        ("binance", {"enableReading": True, "ipRestrict": True, "createTime": 1}, []),
        ("okx", {}, [exchanges.UNVERIFIED]),
        ("okx", {"data": [{"perm": ""}]}, [exchanges.UNVERIFIED]),
        ("okx", {"data": [{"perm": "read_only,withdraw"}]}, ["read_only,withdraw"]),
        ("okx", {"data": [{"perm": "read_only"}]}, []),
        ("bybit", {"result": {}}, [exchanges.UNVERIFIED]),
        ("bybit", {"result": {"readOnly": 0}}, ["read & write"]),
        ("bybit", {"result": {"readOnly": "1"}}, []),
    ],
)
def test_only_a_positive_read_only_answer_passes(name, answer, refused):
    assert exchanges.write_permissions(name, Answers(**{name: answer})) == refused


def test_import_keys_refuses_writable_or_broken_keys(monkeypatch, capsys):
    uid = new_user("alice")
    monkeypatch.setenv("BINANCE_API_KEY", "k1")
    monkeypatch.setenv("BINANCE_API_SECRET", "s1")
    monkeypatch.setenv("BYBIT_API_KEY", "k2")
    monkeypatch.setenv("BYBIT_API_SECRET", "s2")
    monkeypatch.setenv("OKX_API_KEY", "k3")
    monkeypatch.setenv("OKX_API_SECRET", "s3")
    monkeypatch.setenv("OKX_API_PASSPHRASE", "p3")
    clients = {
        "binance": FakeExchange(),
        "bybit": FakeExchange(writable=True),
        "okx": FakeExchange(fail=ccxt.AuthenticationError("invalid key")),
    }
    monkeypatch.setattr(exchanges, "make_client", lambda name, *a: clients[name])
    monkeypatch.setattr(db, "configure", lambda: None)
    cli.import_keys("alice")
    with db.SessionLocal() as s:
        stored = set(s.scalars(select(ApiKey.exchange).where(ApiKey.user_id == uid)))
    assert stored == {"binance"}
    out = capsys.readouterr().out
    assert "bybit: NOT imported" in out and "okx: NOT imported" in out


# --- one sync per user, background worker --------------------------------------


def test_a_running_sync_holds_the_user_lock():
    uid = new_user()
    with sync.user_lock(uid, wait=True):
        assert sync.is_syncing(uid)  # seen from any process, via pg_locks
        assert sync.sync_user(uid, {"okx": FakeExchange()}, NOW, wait=False) is False
    assert not sync.is_syncing(uid)
    assert sync.sync_user(uid, {"okx": FakeExchange()}, NOW, wait=False) is True


def test_syncs_within_an_hour_move_one_snapshot():
    uid = new_user()
    hour = 3600 * 1000
    start = NOW - NOW % hour
    for t in (start + 1000, start + 5 * 60_000, start + hour + 1):
        sync.sync_user(uid, {"okx": FakeExchange()}, t)
    with db.SessionLocal() as s:
        stamps = list(s.scalars(select(Snapshot.timestamp).order_by(Snapshot.timestamp)))
    assert stamps == [start + 5 * 60_000, start + hour + 1]


def test_worker_round_syncs_users_with_keys_and_skips_busy_ones(monkeypatch):
    alice, bob, carol = new_user("alice"), new_user("bob"), new_user("carol")
    with db.SessionLocal() as s, s.begin():
        for uid in (alice, bob):
            s.add(ApiKey(user_id=uid, exchange="okx", api_key="x", secret="x", key_hint="x"))
    synced = []
    monkeypatch.setattr(sync, "_sync_user", lambda uid, clients, now: synced.append(uid))
    with sync.user_lock(bob, wait=True):  # bob is mid-sync from the UI
        counts = sync.sync_round(concurrency=2)
    assert counts == {"synced": 1, "skipped": 1, "failed": 0}
    assert synced == [alice] and carol not in synced


def test_worker_prunes_expired_sessions_and_old_attempts():
    uid = new_user()
    with db.SessionLocal() as s, s.begin():
        s.add(AuthToken(token_hash="old", user_id=uid, created_at=0))
        s.add(AuthToken(token_hash="new", user_id=uid))
        s.add(db.AuthAttempt(key="login-ip:x", at=0))
    worker.prune()
    with db.SessionLocal() as s:
        assert list(s.scalars(select(AuthToken.token_hash))) == ["new"]
        assert s.scalar(select(func.count()).select_from(db.AuthAttempt)) == 0


def test_worker_runs_rounds_until_stopped(monkeypatch):
    stop = threading.Event()
    rounds = []

    def fake_round(concurrency):
        rounds.append(concurrency)
        stop.set()
        return {}

    monkeypatch.setattr(sync, "sync_round", fake_round)
    monkeypatch.setenv("SYNC_INTERVAL_MINUTES", "5")
    monkeypatch.setenv("SYNC_CONCURRENCY", "3")
    worker.run(stop)
    assert rounds == [3]


# --- review follow-ups ---------------------------------------------------------


def test_a_bad_app_secret_stops_production_startup(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("APP_SECRET", '"not-a-key"\n')
    with pytest.raises(RuntimeError, match="not a valid key"):
        security.check_secret()
    monkeypatch.delenv("APP_SECRET")
    with pytest.raises(RuntimeError, match="must be set"):
        security.check_secret()
    from cryptography.fernet import Fernet

    monkeypatch.setenv("APP_SECRET", Fernet.generate_key().decode())
    security.check_secret()


def test_a_key_removed_mid_sync_stays_removed(monkeypatch):
    uid = new_user()
    with db.SessionLocal() as s, s.begin():
        s.add(ApiKey(user_id=uid, exchange="okx", api_key="x", secret="x", key_hint="x"))

    class RemovedWhileFetching(FakeExchange):
        def fetch_balance(self, *a, **kw):
            with db.SessionLocal() as s, s.begin():  # what DELETE /api/keys/okx does
                for model in (ApiKey, Balance, SyncState):
                    s.execute(model.__table__.delete().where(model.user_id == uid))
            return super().fetch_balance(*a, **kw)

    monkeypatch.setattr(sync, "clients_for", lambda s, u: {"okx": RemovedWhileFetching()})
    sync.sync_user(uid, now=NOW)
    with db.SessionLocal() as s:
        for model in (ApiKey, Balance, SyncState):
            assert s.scalar(select(func.count()).select_from(model)) == 0


def test_removing_a_key_doesnt_wait_for_a_running_sync(api):
    headers = signup(api)
    with db.SessionLocal() as s:
        uid = s.scalar(select(User.id))
    with sync.user_lock(uid, wait=True):  # a long first sync is running
        assert api.delete("/api/keys/okx", headers=headers).status_code == 200


def _transfer_row(uid, tx_id):
    return Transaction(
        id=tx_id,
        user_id=uid,
        exchange="okx",
        type="deposit",
        coin="USDT",
        amount=1,
        status="ok",
        timestamp=NOW - 1000,
    )


def test_a_sync_removes_only_the_legacy_none_rows():
    uid = new_user()
    with db.SessionLocal() as s, s.begin():
        for tx_id in ("okx:deposit:None", "okx:withdrawal:None", "okx:deposit:real"):
            s.add(_transfer_row(uid, tx_id))
    failing = FakeExchange(fail=ccxt.NetworkError("down"))
    sync.sync_user(uid, {"okx": failing}, NOW)  # a failed sync touches nothing
    with db.SessionLocal() as s:
        legacy = select(func.count()).where(Transaction.id.like("%:None"))
        assert s.scalar(legacy) == 2
    sync.sync_user(uid, {"okx": FakeExchange()}, NOW)
    with db.SessionLocal() as s:
        ids = set(s.scalars(select(Transaction.id).where(Transaction.user_id == uid)))
    assert not {"okx:deposit:None", "okx:withdrawal:None"} & ids
    assert "okx:deposit:real" in ids  # real history survives
