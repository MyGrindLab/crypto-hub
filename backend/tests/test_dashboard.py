import ccxt
from sqlalchemy import select

from app import db, exchanges, sync
from app.dashboard import build_dashboard
from app.db import PriceHistory, Transaction, User

NOW = 1_700_000_000_000
DAY = exchanges.DAY_MS
T = NOW - 10 * DAY  # inside the default history window


class FakeExchange:
    """Quacks like a ccxt client: ccxt-shaped data, honouring since/until like the real APIs."""

    def __init__(
        self,
        trades=None,
        fail=None,
        deposits=None,
        fail_trades=None,
        fail_funding=None,
        fail_earn=None,
        main_wallet=None,
        writable=False,
        candles=None,
    ):
        self._candles = candles or {}  # symbol -> {day start ms: close}
        self._writable = writable
        self._trades = trades or []
        self._fail_earn = fail_earn
        self._main_wallet = main_wallet or {"BTC": 0.5, "USDT": 100.0, "DOGE": 0}
        self._fail = fail
        self._fail_trades = fail_trades
        self._fail_funding = fail_funding
        self._deposits = deposits or [
            {"id": "d1", "currency": "USDT", "amount": 1000, "status": "ok", "timestamp": T},
            {"id": "d2", "currency": "USDT", "amount": 50, "status": "pending", "timestamp": T},
        ]
        self.markets = {"BTC/USDT": {}, "ETH/USDT": {}, "TON/USDT": {}, "GRAM/USDT": {}}
        self.calls = []  # (method, since, until)

    def _range(self, method, items, since, params):
        until = (params or {}).get("until")
        self.calls.append((method, since, until))
        return [
            i
            for i in items
            if (since is None or i["timestamp"] >= since)
            and (until is None or i["timestamp"] <= until)
        ]

    def load_markets(self):
        return self.markets

    def fetch_balance(self, params=None):
        if self._fail:
            raise self._fail
        if (params or {}).get("type") == "funding":
            if self._fail_funding:
                raise self._fail_funding
            return {"total": {"USDT": 5.0}}
        return {"total": self._main_wallet}

    # Key permission endpoints (read-only unless `writable`)
    def sapi_get_account_apirestrictions(self):
        return {"enableReading": True, "enableWithdrawals": self._writable}

    def private_get_account_config(self):
        return {"data": [{"perm": "read_only,trade" if self._writable else "read_only"}]}

    def private_get_v5_user_query_api(self):
        return {"result": {"readOnly": 0 if self._writable else 1}}

    # Earn endpoints (raw exchange responses: amounts come back as strings)
    def sapi_get_simple_earn_flexible_position(self, params):
        return {"rows": [{"asset": "ETH", "totalAmount": "1.5"}] if params["current"] == 1 else []}

    def sapi_get_simple_earn_locked_position(self, params):
        return {"rows": [{"asset": "DOT", "amount": "10"}]}

    def private_get_finance_savings_balance(self):
        return {"data": [{"ccy": "ETH", "amt": "2"}, {"ccy": "ADA", "amt": "0"}]}

    def private_get_finance_staking_defi_orders_active(self):
        return {"data": [{"investData": [{"ccy": "SOL", "amt": "3"}]}]}

    def private_get_v5_earn_position(self, params):
        if self._fail_earn:
            raise self._fail_earn
        return {"result": {"list": [{"coin": "ETH", "amount": "1"}]}}

    def fetch_tickers(self):
        return {
            "BTC/USDT": {"last": 2000.0},
            "ETH/BTC": {"last": 0.05},
            "SOL/USDT": {"last": None},
            "GRAM/USDT": {"last": 1.0},
            "TON/USDT": {"last": 9.0},  # old ticker, still listed: must not price GRAM
        }

    def fetch_deposits(self, code=None, since=None, params=None):
        return self._range("deposits", self._deposits, since, params)

    def fetch_withdrawals(self, code=None, since=None, params=None):
        withdrawal = {
            "id": "w1",
            "currency": "BTC",
            "amount": 0.1,
            "status": "ok",
            "timestamp": T + 2,
            "fee": {"cost": 0.0002, "currency": "BTC"},
        }
        return self._range("withdrawals", [withdrawal], since, params)

    def fetch_ohlcv(self, symbol, timeframe="1d", since=None, limit=None):
        self.calls.append(("ohlcv", symbol, since))
        days = sorted(d for d in self._candles.get(symbol, {}) if d >= since)[:limit]
        return [[d, 0, 0, 0, self._candles[symbol][d], 0] for d in days]

    def private_get_trade_orders_history_archive(self, params):
        """OKX's order archive, one order per fake trade, newest first, paged with `after`."""
        if self._fail_trades:
            raise self._fail_trades
        self.calls.append(("orders", params.get("after"), None))
        orders = [
            {
                "ordId": t["id"],
                "instId": t["symbol"].replace("/", "-"),
                "side": t["side"],
                "accFillSz": str(t["amount"]),
                "avgPx": str(t.get("price") or ""),
                "fee": str(-t["fee"]["cost"]) if t.get("fee") else "",
                "feeCcy": t["fee"]["currency"] if t.get("fee") else "",
                "fillTime": str(t["timestamp"]),
                "cTime": str(t["timestamp"]),
            }
            for t in sorted(self._trades, key=lambda t: t["id"], reverse=True)
            if ":" not in t["symbol"]  # instType=SPOT
        ]
        if params.get("after"):
            orders = [o for o in orders if o["ordId"] < params["after"]]
        return {"data": orders[: int(params["limit"])]}

    def fetch_my_trades(self, symbol=None, since=None, limit=None, params=None):
        if self._fail_trades:
            raise self._fail_trades
        trades = [t for t in self._trades if symbol is None or t["symbol"] == symbol]
        return self._range("trades", trades, since, params)


BUY = {
    "id": "t1",
    "symbol": "BTC/USDT",
    "side": "buy",
    "amount": 0.6,
    "price": 1500,
    "cost": 900,
    "timestamp": T + 1,
}
PERP = {"id": "t2", "symbol": "BTC/USDT:USDT", "side": "sell", "amount": 1, "timestamp": T + 1}


def by_coin(rows, exchange):
    return {r["coin"]: r for r in rows if r["exchange"] == exchange}


def new_user(name="alice") -> int:
    with db.SessionLocal() as s, s.begin():
        user = User(username=name, password_hash="x")
        s.add(user)
        s.flush()
        return user.id


def run(clients, now=NOW, user_id=None) -> dict:
    """Sync these fake exchanges into a new user's account, then read that user's dashboard."""
    user_id = user_id or new_user()
    sync.sync_user(user_id, clients, now)
    return build_dashboard(user_id)


def test_summary_totals():
    data = run({"okx": FakeExchange([BUY, PERP])})
    rows = by_coin(data["summary"], "okx")

    assert rows["USDT"]["deposited"] == 1000  # pending deposit not counted
    assert rows["USDT"]["balance"] == 105  # main account + funding wallet
    assert rows["BTC"]["bought"] == 0.6
    assert (rows["BTC"]["buy_usd"], rows["BTC"]["buy_usd_qty"]) == (900, 0.6)
    assert rows["BTC"]["trades"] == 1  # the perp trade is skipped
    assert rows["BTC"]["withdrawn"] == 0.1
    assert rows["BTC"]["balance"] == 0.5
    assert "DOGE" not in rows  # zero balances dropped
    assert data["prices"]["BTC"] == 2000 and data["prices"]["USDC"] == 1
    assert "SOL" not in data["prices"]  # tickers without a last price are ignored


def test_non_usd_quote_is_valued_at_the_price_of_its_day():
    eth_btc = {**BUY, "id": "t3", "symbol": "ETH/BTC", "amount": 2, "price": 0.05, "cost": 0.1}
    day = exchanges.day_start(T)
    candles = {"BTC/USDT": {day - DAY: 900.0, day: 1000.0}}
    data = run({"okx": FakeExchange([eth_btc], candles=candles)})
    eth = by_coin(data["summary"], "okx")["ETH"]
    assert eth["buy_usd"] == 100  # 0.1 BTC x 1000 USD that day, not today's 2000
    assert next(t for t in data["transactions"] if t["coin"] == "ETH")["cost_usd"] == 100


def test_non_usd_quote_falls_back_to_todays_price_without_history():
    eth_btc = {**BUY, "id": "t3", "symbol": "ETH/BTC", "amount": 2, "price": 0.05, "cost": 0.1}
    data = run({"okx": FakeExchange([eth_btc])})
    assert by_coin(data["summary"], "okx")["ETH"]["buy_usd"] == 200  # 0.1 BTC x 2000 USD


def test_price_history_is_fetched_once_and_shared():
    day = exchanges.day_start(T)
    eth_btc = {**BUY, "id": "t3", "symbol": "ETH/BTC", "amount": 2, "price": 0.05, "cost": 0.1}
    ex = FakeExchange([eth_btc], candles={"BTC/USDT": {day: 1000.0}})
    user = new_user()
    sync.sync_user(user, {"okx": ex}, NOW)
    with db.SessionLocal() as s:
        stored = {(h.coin, h.day): h.price for h in s.scalars(select(PriceHistory))}
    assert stored[("BTC", day)] == 1000.0  # the trade's quote
    assert ("USDT", day) not in stored  # USD coins are never fetched
    first = [c for c in ex.calls if c[0] == "ohlcv"]
    assert first and all(c[1] == "BTC/USDT" for c in first)
    ex.calls.clear()
    sync.sync_user(new_user("bob"), {"okx": ex}, NOW)  # another user, same days
    assert not [c for c in ex.calls if c[0] == "ohlcv"]


def test_days_without_a_candle_are_remembered_and_today_is_skipped():
    ex = FakeExchange(deposits=[
        {"id": "d1", "currency": "ETH", "amount": 1, "status": "ok", "timestamp": T},
        {"id": "d2", "currency": "ETH", "amount": 1, "status": "ok", "timestamp": NOW - 1},
    ])  # fmt: skip
    user = new_user()
    sync.sync_user(user, {"okx": ex}, NOW)
    with db.SessionLocal() as s:
        stored = {(h.coin, h.day): h.price for h in s.scalars(select(PriceHistory))}
    assert stored == {("ETH", exchanges.day_start(T)): None}
    ex.calls.clear()
    sync.sync_user(user, {"okx": ex}, NOW)
    assert not [c for c in ex.calls if c[0] == "ohlcv"]
    # A week later it is asked again, and an exchange connected since can fill it.
    later = NOW + sync.GAP_RETRY_MS + 1
    ex._candles = {"ETH/USDT": {exchanges.day_start(T): 7.0}}
    sync.sync_user(user, {"okx": ex}, later)
    with db.SessionLocal() as s:
        assert s.get(PriceHistory, ("ETH", exchanges.day_start(T))).price == 7.0


def test_daily_closes_pages_and_uses_the_old_ticker_of_a_renamed_coin(monkeypatch):
    monkeypatch.setattr(exchanges, "OHLCV_PAGE", 2)
    day = exchanges.day_start(T)
    ex = FakeExchange(candles={"TON/USDT": {day + i * DAY: float(i) for i in range(5)}})
    ex.markets = {"TON/USDT": {}}
    closes = exchanges.daily_closes(ex, "GRAM", day + 1, day + 3 * DAY)
    assert closes == {day + DAY: 1.0, day + 2 * DAY: 2.0, day + 3 * DAY: 3.0}
    assert exchanges.daily_closes(ex, "XYZ", day, day) is None


def test_a_failing_part_is_a_warning_not_an_exchange_error():
    bad = ccxt.BadRequest("Can't query order earlier than 2 years")
    ex = FakeExchange([BUY], fail_trades=bad, fail_funding=ccxt.PermissionDenied("no funding"))
    data = run({"bybit": ex})
    bybit = next(e for e in data["exchanges"] if e["name"] == "bybit")
    assert bybit["state"] == "ok"
    assert any("trades" in w and "2 years" in w for w in bybit["warnings"])
    assert any("funding" in w for w in bybit["warnings"])
    assert {t["type"] for t in data["transactions"]} == {"deposit", "withdrawal"}


def test_derivative_trades_are_skipped_and_order_is_newest_first():
    data = run({"bybit": FakeExchange([BUY, PERP])})
    types = [t["type"] for t in data["transactions"]]
    assert types == ["withdrawal", "buy", "deposit", "deposit"]
    buy = data["transactions"][1]
    assert (buy["coin"], buy["quote"], buy["cost"]) == ("BTC", "USDT", 900)


def test_binance_fetches_trades_per_pair():
    data = run({"binance": FakeExchange([BUY])})
    assert by_coin(data["summary"], "binance")["BTC"]["bought"] == 0.6


def test_one_failing_exchange_does_not_hide_the_others():
    clients = {
        "okx": FakeExchange([BUY]),
        "bybit": FakeExchange(fail=ccxt.AuthenticationError("bad key")),
    }
    data = run(clients)
    state = {e["name"]: e["state"] for e in data["exchanges"]}
    assert state == {"binance": "not_configured", "okx": "ok", "bybit": "error"}
    assert "bad key" in next(e["error"] for e in data["exchanges"] if e["name"] == "bybit")
    assert {t["exchange"] for t in data["transactions"]} == {"okx"}


def test_clients_are_spot_and_get_the_passphrase():
    client = exchanges.make_client("okx", "k", "s", "p")
    assert client.password == "p"
    assert client.options["defaultType"] == "spot"


OLD = NOW - 4 * 365 * DAY  # four years ago
OLD_DEPOSIT = {"id": "old", "currency": "BTC", "amount": 2, "status": "ok", "timestamp": OLD}


def test_windowed_exchange_covers_five_years_without_gaps(monkeypatch):
    monkeypatch.delenv("HISTORY_DAYS", raising=False)  # default: 5 years
    ex = FakeExchange(deposits=[OLD_DEPOSIT])
    data = run({"binance": ex})

    windows = [(s, u) for m, s, u in ex.calls if m == "deposits"]
    assert windows[0][0] == NOW - 1825 * DAY and windows[-1][1] == NOW
    assert all(u - s < 90 * DAY for s, u in windows)  # Binance: at most 90 days per request
    assert all(b[0] == a[1] + 1 for a, b in zip(windows, windows[1:], strict=False))  # no gaps
    assert by_coin(data["summary"], "binance")["BTC"]["deposited"] == 2


def test_bybit_trades_use_7_day_windows_within_2_years():
    ex = FakeExchange([BUY])
    run({"bybit": ex})
    windows = [(s, u) for m, s, u in ex.calls if m == "trades"]
    assert windows[0][0] == NOW - 720 * DAY  # Bybit rejects anything at the 2-year edge
    assert all(u - s < 7 * DAY for s, u in windows)


def test_unwindowed_exchange_pages_back_from_now_and_drops_too_old(monkeypatch):
    monkeypatch.setenv("HISTORY_DAYS", "365")
    ex = FakeExchange(deposits=[OLD_DEPOSIT])
    data = run({"okx": ex})
    assert ("deposits", None, None) in ex.calls  # OKX: paged backwards from now, no time range
    assert "BTC" not in {r["coin"] for r in data["summary"] if r["deposited"]}


def test_binance_earn_is_counted_once_under_its_real_coin():
    ex = FakeExchange(main_wallet={"LDETH": 1.5, "LDO": 7.0, "ETH": 0.5})
    rows = by_coin(run({"binance": ex})["summary"], "binance")
    assert (rows["ETH"]["balance"], rows["ETH"]["earn"]) == (2.0, 1.5)  # wallet 0.5 + earn 1.5
    assert rows["DOT"]["balance"] == rows["DOT"]["earn"] == 10  # locked product
    assert "LDETH" not in rows  # the spot-wallet mirror of flexible Earn is dropped
    assert rows["LDO"]["balance"] == 7  # a real coin that merely starts with "LD" stays


def test_okx_earn_includes_savings_and_staking():
    rows = by_coin(run({"okx": FakeExchange()})["summary"], "okx")
    assert rows["ETH"]["earn"] == 2 and rows["SOL"]["earn"] == 3
    assert "ADA" not in rows


def test_earn_without_permission_is_a_warning():
    ex = FakeExchange(fail_earn=ccxt.PermissionDenied("10005"))
    data = run({"bybit": ex})
    bybit = next(e for e in data["exchanges"] if e["name"] == "bybit")
    assert bybit["state"] == "ok"
    assert "earn: the API key has no read permission for this" in bybit["warnings"]
    assert by_coin(data["summary"], "bybit")["BTC"]["balance"] == 0.5


TON_BUY = {**BUY, "id": "t9", "symbol": "TON/USDT", "amount": 100, "price": 3, "cost": 300}


def test_renamed_coin_history_and_balance_show_under_the_new_ticker():
    ex = FakeExchange([TON_BUY], main_wallet={"GRAM": 60.0, "TON": 40.0})
    data = run({"binance": ex})
    rows = by_coin(data["summary"], "binance")

    assert "TON" not in rows
    gram = rows["GRAM"]
    assert gram["balance"] == 100  # 60 GRAM + 40 leftover TON
    assert (gram["bought"], gram["buy_usd"]) == (
        100,
        300,
    )  # found via TON/USDT though only GRAM held
    assert data["prices"]["GRAM"] == 1.0  # not the old TON price
    assert data["transactions"][1]["coin"] == "GRAM"


def test_a_fee_in_the_old_ticker_counts_as_paid_in_the_coin():
    ton = {**BUY, "id": "t9", "symbol": "TON/USDT", "amount": 10, "price": 2, "cost": 20,
           "fee": {"cost": 0.01, "currency": "TON"}}  # fmt: skip
    data = run({"okx": FakeExchange([ton])})
    gram = by_coin(data["summary"], "okx")["GRAM"]
    assert next(t for t in data["transactions"] if t["coin"] == "GRAM")["fee_coin"] == "GRAM"
    assert round(gram["avg_cost"], 9) == round(20 / 9.99, 9)  # fee shrank the amount, no USD added


def test_a_later_exchange_fills_days_the_first_has_no_candle_for():
    day = exchanges.day_start(T)
    deposits = [
        {"id": "d1", "currency": "ETH", "amount": 1, "status": "ok", "timestamp": T - 5 * DAY},
        {"id": "d2", "currency": "ETH", "amount": 1, "status": "ok", "timestamp": T},
    ]
    late = FakeExchange(deposits=deposits, candles={"ETH/USDT": {day: 20.0}})  # listed later
    early = FakeExchange(deposits=[], candles={"ETH/USDT": {day - 5 * DAY: 10.0, day: 21.0}})
    sync.sync_user(new_user(), {"binance": late, "okx": early}, NOW)
    with db.SessionLocal() as s:
        stored = {h.day: h.price for h in s.scalars(select(PriceHistory))}
    assert stored == {day - 5 * DAY: 10.0, day: 20.0}  # the first exchange's price wins


def test_no_gap_is_recorded_while_an_exchange_fails():
    deposits = [{"id": "d1", "currency": "ETH", "amount": 1, "status": "ok", "timestamp": T}]
    first = FakeExchange(deposits=deposits)  # lists ETH/USDT but has no candle
    broken = FakeExchange(deposits=[])

    def fail(*args, **kwargs):
        raise ccxt.NetworkError("down")

    broken.fetch_ohlcv = fail
    sync.sync_user(new_user(), {"binance": first, "okx": broken}, NOW)
    with db.SessionLocal() as s:
        assert not s.scalars(select(PriceHistory)).all()  # asked again next sync


def test_okx_trades_come_from_the_order_archive_in_full(monkeypatch):
    monkeypatch.setattr(exchanges, "OKX_ORDERS_PAGE", 2)
    old = NOW - 300 * DAY  # long past the 90 days OKX serves fills for
    orders = [
        {**BUY, "id": "o1", "timestamp": old},
        {**BUY, "id": "o2", "symbol": "ETH/USDT", "amount": 2, "price": 100, "cost": 200,
         "timestamp": old + 1, "fee": {"cost": 0.002, "currency": "ETH"}},
        {**BUY, "id": "o3", "symbol": "GRAMOFF2026061601/USDT", "amount": 159.7444, "price": 1.252,
         "cost": 200, "timestamp": old + 2, "fee": {"cost": 0.1277, "currency": "GRAM"}},
    ]  # fmt: skip
    ex = FakeExchange(orders)
    user = new_user()
    with db.SessionLocal() as s, s.begin():  # stored per fill by the old code: replaced
        s.add(Transaction(user_id=user, id="okx:trade:f1", exchange="okx", type="buy", coin="BTC",
                          amount=0.6, status="ok", timestamp=old))  # fmt: skip
    sync.sync_user(user, {"okx": ex}, NOW)
    sync.sync_user(user, {"okx": ex}, NOW + DAY)  # incremental: the archive is still read whole
    data = build_dashboard(user)
    trades = {t["id"]: t for t in data["transactions"] if t["type"] == "buy"}
    assert set(trades) == {"okx:trade:ord:o1", "okx:trade:ord:o2", "okx:trade:ord:o3"}
    assert trades["okx:trade:ord:o2"]["fee"] == 0.002  # OKX reports fees negative
    gram = by_coin(data["summary"], "okx")["GRAM"]  # OKX's renamed TON instrument
    assert gram["bought"] == 159.7444 and round(gram["buy_usd"], 6) == round(159.7444 * 1.252, 6)
    assert [c for c in ex.calls if c[0] == "orders"][1][1] == "o2"  # paged with `after`


def test_okx_order_archive_failure_keeps_stored_trades():
    user = new_user()
    sync.sync_user(user, {"okx": FakeExchange([BUY])}, NOW)
    sync.sync_user(
        user, {"okx": FakeExchange([BUY], fail_trades=ccxt.ExchangeError("x"))}, NOW + DAY
    )
    assert by_coin(build_dashboard(user)["summary"], "okx")["BTC"]["bought"] == 0.6


def test_swapped_okx_instrument_folds_under_the_new_ticker():
    assert exchanges.canonical("GRAMOFF2026061601") == "GRAM"
    assert exchanges.canonical("TON") == "GRAM"
    assert exchanges.canonical("OFFICIAL") == "OFFICIAL"  # not the <coin>OFF<date> shape
