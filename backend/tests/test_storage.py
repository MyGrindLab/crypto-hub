"""Database behaviour (incremental sync, persistence, per-user isolation) and the HTTP API."""

import ccxt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import db, exchanges, main, security, sync
from app.dashboard import build_dashboard
from app.db import ApiKey, SyncState
from tests.test_dashboard import BUY, DAY, NOW, FakeExchange, T, by_coin, new_user


def test_second_sync_is_incremental_and_keeps_history_the_exchange_dropped():
    uid = new_user()
    sync.sync_user(uid, {"okx": FakeExchange([BUY])}, NOW)
    first = {t["id"] for t in build_dashboard(uid)["transactions"]}

    later = NOW + 30 * DAY
    gone = FakeExchange([], deposits=[])  # the exchange no longer serves the old records
    bybit = FakeExchange([BUY])
    sync.sync_user(uid, {"okx": gone, "bybit": bybit}, later)
    data = build_dashboard(uid)
    assert first <= {t["id"] for t in data["transactions"]}  # stored history survives
    assert len(data["snapshots"]) == 2

    starts = [s for m, s, _ in bybit.calls if m == "deposits"]
    assert starts[0] == later - 1825 * DAY  # first bybit sync: the full history
    bybit.calls.clear()
    sync.sync_user(uid, {"bybit": bybit}, later + DAY)
    starts = [s for m, s, _ in bybit.calls if m == "deposits"]
    # Next one: from the last sync minus the overlap, or earlier if a transfer is still pending
    # (the fake's deposit d2 at T): it is re-fetched until its status settles.
    assert starts[0] == T < later - sync.OVERLAP_MS
    assert starts[-1] < later - sync.OVERLAP_MS + 30 * DAY  # not the 5-year walk again


def test_resync_updates_a_record_in_place():
    uid = new_user()
    pending = {"id": "d9", "currency": "USDT", "amount": 7, "status": "pending", "timestamp": T}
    sync.sync_user(uid, {"okx": FakeExchange(deposits=[pending])}, NOW)
    done = {**pending, "status": "ok"}
    sync.sync_user(uid, {"okx": FakeExchange(deposits=[done])}, NOW + DAY)
    deposits = [t for t in build_dashboard(uid)["transactions"] if t["type"] == "deposit"]
    assert [(t["id"], t["status"]) for t in deposits] == [("okx:deposit:d9", "ok")]


def test_failed_history_part_is_retried_from_the_same_point():
    uid = new_user()
    sync.sync_user(uid, {"okx": FakeExchange([BUY])}, NOW)
    sync.sync_user(uid, {"okx": FakeExchange(fail_trades=ccxt.NetworkError("x"))}, NOW + DAY)
    with db.SessionLocal() as s:
        assert s.get(SyncState, (uid, "okx")).history_until == NOW  # not advanced


def test_failed_exchange_keeps_its_last_good_data():
    uid = new_user()
    sync.sync_user(uid, {"okx": FakeExchange([BUY])}, NOW)
    sync.sync_user(uid, {"okx": FakeExchange(fail=ccxt.NetworkError("down"))}, NOW + DAY)
    data = build_dashboard(uid)
    assert next(e for e in data["exchanges"] if e["name"] == "okx")["state"] == "error"
    assert by_coin(data["summary"], "okx")["BTC"]["balance"] == 0.5


def test_users_only_see_their_own_portfolio():
    alice, bob = new_user("alice"), new_user("bob")
    sync.sync_user(alice, {"okx": FakeExchange([BUY])}, NOW)
    sync.sync_user(bob, {"bybit": FakeExchange(main_wallet={"ETH": 3.0}, deposits=[])}, NOW)
    a, b = build_dashboard(alice), build_dashboard(bob)
    assert {r["exchange"] for r in a["summary"]} == {"okx"}
    assert {r["exchange"] for r in b["summary"]} == {"bybit"}
    assert all(t["exchange"] == "okx" for t in a["transactions"])
    assert [e["state"] for e in b["exchanges"]] == ["not_configured", "not_configured", "ok"]


# --- API -------------------------------------------------------------------------


@pytest.fixture
def api(monkeypatch):
    started = []
    monkeypatch.setattr(sync, "start_sync", started.append)
    client = TestClient(main.app)
    client.started = started
    return client


def signup(api, name="alice"):
    res = api.post("/api/auth/register", json={"username": name, "password": "correct horse"})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_auth_flow(api):
    assert api.get("/api/dashboard").status_code == 401
    headers = signup(api)
    assert api.get("/api/me", headers=headers).json() == {"username": "alice"}
    again = api.post("/api/auth/register", json={"username": "alice", "password": "x" * 8})
    assert again.status_code == 409
    wrong = api.post("/api/auth/login", json={"username": "alice", "password": "wrong pass"})
    assert wrong.status_code == 401
    ok = api.post("/api/auth/login", json={"username": "alice", "password": "correct horse"})
    assert ok.status_code == 200
    api.post("/api/auth/logout", headers=headers)
    assert api.get("/api/me", headers=headers).status_code == 401


def test_dashboard_api_is_per_user(api):
    alice, bob = signup(api, "alice"), signup(api, "bob")
    with db.SessionLocal() as s:
        uid = s.scalar(select(db.User.id).where(db.User.username == "alice"))
    sync.sync_user(uid, {"okx": FakeExchange([BUY])}, NOW)
    assert api.get("/api/dashboard", headers=alice).json()["summary"]
    assert api.get("/api/dashboard", headers=bob).json()["summary"] == []


def test_keys_are_checked_stored_encrypted_and_start_a_sync(api, monkeypatch):
    headers = signup(api)
    monkeypatch.setattr(exchanges, "make_client", lambda *a: FakeExchange())
    body = {"api_key": "public-key-1234", "secret": "very-secret"}

    assert api.put("/api/keys/okx", json=body, headers=headers).status_code == 422  # passphrase
    assert api.put("/api/keys/binance", json=body, headers=headers).status_code == 200
    assert api.started  # a sync was kicked off

    keys = {k["exchange"]: k for k in api.get("/api/keys", headers=headers).json()}
    assert keys["binance"]["configured"] and keys["binance"]["key_hint"] == "1234"
    assert not keys["bybit"]["configured"]
    with db.SessionLocal() as s:
        stored = s.scalar(select(ApiKey))
        assert "very-secret" not in stored.secret  # encrypted at rest
        assert security.decrypt(stored.secret) == "very-secret"

    assert api.delete("/api/keys/binance", headers=headers).status_code == 200
    assert not api.get("/api/keys", headers=headers).json()[0]["configured"]


def test_a_rejected_key_is_not_saved(api, monkeypatch):
    headers = signup(api)
    monkeypatch.setattr(
        exchanges, "make_client", lambda *a: FakeExchange(fail=ccxt.AuthenticationError("bad"))
    )
    res = api.put("/api/keys/bybit", json={"api_key": "k", "secret": "s"}, headers=headers)
    assert res.status_code == 400 and "bad" in res.json()["detail"]
    assert not any(k["configured"] for k in api.get("/api/keys", headers=headers).json())


def test_binance_between_full_scans_only_searches_coins_that_moved():
    uid = new_user()
    settled = {
        "id": "d0",
        "currency": "USDT",
        "amount": 1,
        "status": "ok",
        "timestamp": NOW - 99 * DAY,
    }
    ex = FakeExchange([BUY], deposits=[settled])  # nothing pending, nothing recent
    hour = 3_600_000

    def pairs_searched(now):
        ex.calls.clear()
        sync.sync_user(uid, {"binance": ex}, now)
        return sum(1 for method, *_ in ex.calls if method == "trades")

    assert pairs_searched(NOW) == 2  # first sync: every pair held (BTC/USDT, ETH/USDT)
    assert pairs_searched(NOW + hour) == 0  # nothing moved
    ex._main_wallet = {**ex._main_wallet, "BTC": 0.7}
    assert pairs_searched(NOW + 2 * hour) == 1  # only BTC changed
    assert pairs_searched(NOW + 2 * DAY) == 2  # the daily full scan
    btc = by_coin(build_dashboard(uid)["summary"], "binance")["BTC"]
    assert btc["trades"] == 1  # the trade was stored once, not per scan


@pytest.mark.parametrize("name", exchanges.EXCHANGES)
def test_a_key_that_can_trade_or_withdraw_is_refused(api, monkeypatch, name):
    headers = signup(api)
    monkeypatch.setattr(exchanges, "make_client", lambda *a: FakeExchange(writable=True))
    body = {"api_key": "k", "secret": "s", "passphrase": "p"}
    res = api.put(f"/api/keys/{name}", json=body, headers=headers)
    assert res.status_code == 400 and "not read-only" in res.json()["detail"]
    assert not any(k["configured"] for k in api.get("/api/keys", headers=headers).json())
    assert not api.started


def test_a_key_widened_after_saving_stops_syncing():
    uid = new_user()
    sync.sync_user(uid, {"bybit": FakeExchange([BUY])}, NOW)
    sync.sync_user(uid, {"bybit": FakeExchange([BUY], writable=True)}, NOW + DAY)
    bybit = build_dashboard(uid)["exchanges"][2]
    assert bybit["state"] == "error" and "not read-only" in bybit["error"]


def test_read_only_keys_pass_on_every_exchange():
    for name in exchanges.EXCHANGES:
        assert exchanges.write_permissions(name, FakeExchange()) == []
    assert exchanges.write_permissions("binance", FakeExchange(writable=True)) == [
        "enableWithdrawals"
    ]
