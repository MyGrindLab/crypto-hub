"""Live open orders: per-exchange calls, normalization, isolation, cache, HTTP route."""

import threading
import time

import ccxt
import pytest
from fastapi.testclient import TestClient

from app import exchanges, main, orders
from tests.test_dashboard import FakeExchange, new_user

TS = 1_700_000_000_000


def order(oid, symbol="BTC/USDT", side="buy", ts=TS, **extra):
    return {
        "id": oid,
        "symbol": symbol,
        "side": side,
        "type": "limit",
        "price": 100.0,
        "amount": 2.0,
        "filled": 0.5,
        "remaining": 1.5,
        "timestamp": ts,
        **extra,
    }


def key(params):
    p = {k: v for k, v in params.items() if k not in ("paginate", "paginationCalls")}
    return tuple(sorted(p.items()))


class OrdersExchange(FakeExchange):
    """Records every fetch_open_orders call; `responses` maps a params key to a list or an
    exception; `paginate_fails` makes the paginated attempt raise a ccxt error."""

    def __init__(self, responses=None, paginate_fails=False, delay=0, **kw):
        super().__init__(**kw)
        self.responses = responses or {}
        self.paginate_fails = paginate_fails
        self.delay = delay
        self.options = {}
        self.order_calls = []  # (symbol, params)

    def fetch_open_orders(self, symbol=None, since=None, limit=None, params=None):
        params = dict(params or {})
        self.order_calls.append((symbol, params))
        if self.delay:
            time.sleep(self.delay)
        if params.get("paginate") and self.paginate_fails:
            raise ccxt.NetworkError("pagination unsupported")
        res = self.responses.get(key(params), [])
        if isinstance(res, Exception):
            raise res
        return res


@pytest.fixture(autouse=True)
def clean_cache():
    orders.clear_cache()
    yield
    orders.clear_cache()


def get(name, ex):
    return exchanges.fetch_open_orders(name, ex)


# --- exact calls per exchange -----------------------------------------------------


def test_binance_is_one_plain_symbolless_spot_call():
    ex = OrdersExchange({(("type", "spot"),): [order("1")]})
    res = get("binance", ex)
    assert ex.order_calls == [(None, {"type": "spot"})]  # no paginate params
    assert ex.options["warnOnFetchOpenOrdersWithoutSymbol"] is False
    assert [o["id"] for o in res["orders"]] == ["binance:1"]


def test_okx_makes_regular_trigger_and_conditional_oco_calls():
    ex = OrdersExchange()
    get("okx", ex)
    assert ex.order_calls == [
        (None, {"instType": "SPOT", "paginate": True, "paginationCalls": 5}),
        (None, {"instType": "SPOT", "trigger": True, "paginate": True, "paginationCalls": 5}),
        (
            None,
            {
                "instType": "SPOT",
                "trigger": True,
                "ordType": "conditional,oco",
                "paginate": True,
                "paginationCalls": 5,
            },
        ),
    ]


def test_bybit_makes_spot_and_trigger_calls():
    ex = OrdersExchange()
    get("bybit", ex)
    assert ex.order_calls == [
        (None, {"type": "spot", "paginate": True, "paginationCalls": 5}),
        (None, {"type": "spot", "trigger": True, "paginate": True, "paginationCalls": 5}),
    ]


@pytest.mark.parametrize("name,n", [("okx", 3), ("bybit", 2)])
def test_paginated_failure_is_retried_plain(name, n):
    ex = OrdersExchange(paginate_fails=True)
    get(name, ex)
    assert len(ex.order_calls) == 2 * n
    plain = [p for _, p in ex.order_calls if "paginate" not in p]
    assert len(plain) == n


def test_binance_error_is_not_retried():
    ex = OrdersExchange({(("type", "spot"),): ccxt.ExchangeError("boom")})
    with pytest.raises(ccxt.ExchangeError):
        get("binance", ex)
    assert len(ex.order_calls) == 1


# --- normalization and filters ----------------------------------------------------


def test_normalized_shape_and_canonical_coin():
    ex = OrdersExchange({(("type", "spot"),): [order("7", "TON/USDT", side="SELL", type="LIMIT")]})
    (o,) = get("binance", ex)["orders"]
    assert o == {
        "id": "binance:7",
        "exchange": "binance",
        "symbol": "TON/USDT",
        "coin": "GRAM",
        "quote": "USDT",
        "side": "sell",
        "type": "limit",
        "trigger": False,
        "price": 100.0,
        "stop_price": None,
        "amount": 2.0,
        "filled": 0.5,
        "remaining": 1.5,
        "timestamp": TS,
    }


def test_filters_non_spot_bad_side_and_missing_id_and_dedupes():
    raw = [
        order("1"),
        order("1", amount=99),  # duplicate id: first wins
        order("2", "BTC/USDT:USDT"),
        order("3", "BTCUSDT"),
        order("4", side="short"),
        order("5", side=None),
        order(None),
        order("6", side="Buy"),
    ]
    res = get("binance", OrdersExchange({(("type", "spot"),): raw}))["orders"]
    assert [o["id"] for o in res] == ["binance:1", "binance:6"]
    assert res[0]["amount"] == 2.0
    assert res[1]["side"] == "buy"


def test_dedupe_across_calls_keeps_the_regular_copy():
    ex = OrdersExchange(
        {
            key({"type": "spot"}): [order("1")],
            key({"type": "spot", "trigger": True}): [order("1"), order("2")],
        }
    )
    res = {o["id"]: o for o in get("bybit", ex)["orders"]}
    assert set(res) == {"bybit:1", "bybit:2"}
    assert res["bybit:1"]["trigger"] is False
    assert res["bybit:2"]["trigger"] is True


@pytest.mark.parametrize(
    "extra,expected",
    [
        ({"triggerPrice": 10, "stopPrice": 11}, 10.0),
        ({"triggerPrice": 0, "stopPrice": 11}, 11.0),
        ({"triggerPrice": None, "stopPrice": "", "stopLossPrice": 12}, 12.0),
        ({"takeProfitPrice": 13}, 13.0),
        ({"stopLossPrice": 12, "takeProfitPrice": 13}, 12.0),
        ({"triggerPrice": 0, "stopPrice": 0}, None),
        ({}, None),
    ],
)
def test_stop_price_fallback_chain(extra, expected):
    n = exchanges.normalize_order("binance", order("1", **extra))
    assert n["stop_price"] == expected
    assert n["trigger"] is (expected is not None)


def test_trigger_flag_from_algo_call_without_stop_price():
    n = exchanges.normalize_order("okx", order("1"), trigger=True)
    assert n["trigger"] is True and n["stop_price"] is None


def test_missing_numbers():
    n = exchanges.normalize_order(
        "okx", order("1", price=None, amount=None, filled=None, remaining=None, ts=None)
    )
    assert (n["price"], n["amount"], n["filled"], n["remaining"], n["timestamp"]) == (
        None,
        0.0,
        0.0,
        None,
        None,
    )


# --- isolation and errors ---------------------------------------------------------


def three(**over):
    clients = {
        "binance": OrdersExchange({key({"type": "spot"}): [order("b", ts=TS + 1)]}),
        "okx": OrdersExchange({key({"instType": "SPOT"}): [order("o", ts=TS + 3)]}),
        "bybit": OrdersExchange({key({"type": "spot"}): [order("y", ts=None)]}),
    }
    clients.update(over)
    return clients


def rows(payload):
    return {e["name"]: e for e in payload["exchanges"]}


def test_all_ok_sorted_newest_first_nulls_last():
    p = orders.open_orders(1, three())
    assert [e["name"] for e in p["exchanges"]] == ["binance", "okx", "bybit"]
    assert all(e["state"] == "ok" and e["error"] is None for e in p["exchanges"])
    assert [o["id"] for o in p["orders"]] == ["okx:o", "binance:b", "bybit:y"]
    assert isinstance(p["generated_at"], int)


def test_writable_key_is_an_error_and_nothing_is_fetched():
    bad = OrdersExchange(writable=True)
    p = orders.open_orders(1, three(okx=bad))
    assert rows(p)["okx"]["state"] == "error"
    assert "not read-only" in rows(p)["okx"]["error"]
    assert bad.order_calls == []
    assert rows(p)["binance"]["state"] == "ok"
    assert [o["id"] for o in p["orders"]] == ["binance:b", "bybit:y"]


def test_ccxt_error_marks_only_that_exchange():
    bad = OrdersExchange({key({"type": "spot"}): ccxt.AuthenticationError("bad key")})
    p = orders.open_orders(1, three(binance=bad))
    r = rows(p)
    assert r["binance"]["state"] == "error" and "bad key" in r["binance"]["error"]
    assert r["okx"]["state"] == "ok" and r["bybit"]["state"] == "ok"
    assert len(p["orders"]) == 2


def test_unexpected_error_is_generic():
    bad = OrdersExchange({key({"type": "spot"}): RuntimeError("secret detail")})
    p = orders.open_orders(1, three(binance=bad))
    assert rows(p)["binance"]["error"] == "unexpected error (RuntimeError)"


def test_failed_algo_call_is_a_warning_and_state_stays_ok():
    ex = OrdersExchange(
        {
            key({"instType": "SPOT"}): [order("o")],
            key({"instType": "SPOT", "trigger": True}): ccxt.ExchangeError("no algo"),
            key({"instType": "SPOT", "trigger": True, "ordType": "conditional,oco"}): [order("c")],
        }
    )
    p = orders.open_orders(1, {"okx": ex})
    okx = rows(p)["okx"]
    assert okx["state"] == "ok" and okx["error"] is None
    assert len(okx["warnings"]) == 1 and "no algo" in okx["warnings"][0]
    assert sorted(o["id"] for o in p["orders"]) == ["okx:c", "okx:o"]
    assert {o["id"]: o["trigger"] for o in p["orders"]} == {"okx:c": True, "okx:o": False}


def test_failed_bybit_trigger_call_is_a_warning():
    ex = OrdersExchange(
        {
            key({"type": "spot"}): [order("1")],
            key({"type": "spot", "trigger": True}): ccxt.ExchangeError("nope"),
        }
    )
    bybit = rows(orders.open_orders(1, {"bybit": ex}))["bybit"]
    assert bybit["state"] == "ok" and len(bybit["warnings"]) == 1


def test_slow_exchange_times_out_others_returned(monkeypatch):
    monkeypatch.setattr(orders, "DEADLINE_S", 0.2)
    slow = OrdersExchange({key({"type": "spot"}): [order("s")]}, delay=1.5)
    t0 = time.monotonic()
    p = orders.open_orders(1, three(binance=slow))
    assert time.monotonic() - t0 < 1.2
    assert rows(p)["binance"]["state"] == "error"
    assert rows(p)["binance"]["error"] == "timed out"
    assert rows(p)["okx"]["state"] == "ok"
    assert [o["id"] for o in p["orders"]] == ["okx:o", "bybit:y"]


def test_no_keys_means_every_exchange_not_configured():
    p = orders.open_orders(1, {})
    assert [(e["name"], e["state"]) for e in p["exchanges"]] == [
        ("binance", "not_configured"),
        ("okx", "not_configured"),
        ("bybit", "not_configured"),
    ]
    assert p["orders"] == []


def test_partially_configured_user():
    p = orders.open_orders(1, {"okx": OrdersExchange()})
    assert rows(p)["binance"]["state"] == "not_configured"
    assert rows(p)["okx"]["state"] == "ok"


# --- cache ------------------------------------------------------------------------


def test_cache_serves_within_ttl_and_expires(monkeypatch):
    ex = OrdersExchange()
    clients = {"binance": ex}
    first = orders.open_orders(1, clients)
    assert orders.open_orders(1, clients) is first
    assert len(ex.order_calls) == 1
    assert orders.CACHE_TTL_S == 15.0 and orders.REFRESH_MIN_S == 5.0

    real = time.monotonic()
    monkeypatch.setattr(orders.time, "monotonic", lambda: real + 16)
    second = orders.open_orders(1, clients)
    assert second is not first
    assert len(ex.order_calls) == 2


def test_refresh_ignored_within_floor_then_honored(monkeypatch):
    ex = OrdersExchange()
    clients = {"binance": ex}
    first = orders.open_orders(1, clients)
    assert orders.open_orders(1, clients, refresh=True) is first
    assert len(ex.order_calls) == 1

    real = time.monotonic()
    monkeypatch.setattr(orders.time, "monotonic", lambda: real + 6)
    assert orders.open_orders(1, clients) is first  # still within TTL without refresh
    fresh = orders.open_orders(1, clients, refresh=True)
    assert fresh is not first and len(ex.order_calls) == 2


def test_refresh_floor_monkeypatched_to_zero(monkeypatch):
    ex = OrdersExchange()
    orders.open_orders(1, {"binance": ex})
    monkeypatch.setattr(orders, "REFRESH_MIN_S", 0.0)
    orders.open_orders(1, {"binance": ex}, refresh=True)
    assert len(ex.order_calls) == 2


def test_clear_cache_forces_refetch():
    ex = OrdersExchange()
    orders.open_orders(1, {"binance": ex})
    orders.clear_cache()
    orders.open_orders(1, {"binance": ex})
    assert len(ex.order_calls) == 2


def test_users_do_not_share_cache():
    a = OrdersExchange({key({"type": "spot"}): [order("a")]})
    b = OrdersExchange({key({"type": "spot"}): [order("b")]})
    pa = orders.open_orders(1, {"binance": a})
    pb = orders.open_orders(2, {"binance": b})
    assert [o["id"] for o in pa["orders"]] == ["binance:a"]
    assert [o["id"] for o in pb["orders"]] == ["binance:b"]
    assert orders.open_orders(1, {"binance": a}) is pa


def test_concurrent_calls_for_one_user_fetch_once():
    ex = OrdersExchange(delay=0.3)
    results = []
    ts = [
        threading.Thread(target=lambda: results.append(orders.open_orders(1, {"binance": ex})))
        for _ in range(4)
    ]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(ex.order_calls) == 1
    assert all(r is results[0] for r in results)


def test_default_clients_come_from_the_stored_keys(monkeypatch):
    uid = new_user()
    seen = []
    ex = OrdersExchange({key({"type": "spot"}): [order("1")]})
    monkeypatch.setattr(
        orders.sync, "clients_for", lambda s, user_id: seen.append(user_id) or {"binance": ex}
    )
    p = orders.open_orders(uid)
    assert seen == [uid]
    assert [o["id"] for o in p["orders"]] == ["binance:1"]


# --- HTTP -------------------------------------------------------------------------


@pytest.fixture
def api():
    return TestClient(main.app)


def signup(api, name="alice"):
    res = api.post("/api/auth/register", json={"username": name, "password": "correct horse"})
    assert res.status_code == 200
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_route_requires_a_token(api):
    assert api.get("/api/orders").status_code == 401
    assert api.get("/api/orders", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_route_for_a_user_without_keys(api):
    res = api.get("/api/orders", headers=signup(api))
    assert res.status_code == 200
    body = res.json()
    assert set(body) == {"generated_at", "exchanges", "orders"}
    assert body["orders"] == []
    assert body["exchanges"] == [
        {"name": n, "state": "not_configured", "error": None, "warnings": []}
        for n in ("binance", "okx", "bybit")
    ]


def test_route_passes_refresh_and_is_per_user(api, monkeypatch):
    alice, bob = signup(api, "alice"), signup(api, "bob")
    calls = []

    def fake(user_id, clients=None, refresh=False):
        calls.append((user_id, refresh))
        return {"generated_at": 1, "exchanges": [], "orders": []}

    monkeypatch.setattr(main.orders, "open_orders", fake)
    api.get("/api/orders", headers=alice)
    api.get("/api/orders?refresh=1", headers=bob)
    assert [r for _, r in calls] == [False, True]
    assert calls[0][0] != calls[1][0]
