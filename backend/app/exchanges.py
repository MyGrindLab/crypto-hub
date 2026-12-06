"""Read-only access to Binance, OKX and Bybit through ccxt, normalized to one record shape."""

import logging
import os
import re
import time

import ccxt

log = logging.getLogger(__name__)

DAY_MS = 86_400_000
# Binance has no "all my trades" call, so trades are fetched per pair: <coin>/<quote>.
BINANCE_QUOTES = ("USDT", "USDC", "FDUSD", "BTC", "ETH", "BNB", "EUR")

# Longest time range one request may cover, in days. Longer history is walked window by window.
# Anything not listed has no range limit and is paged backwards from now instead.
WINDOW_DAYS = {
    ("binance", "transfers"): 90,
    ("bybit", "transfers"): 30,
    ("bybit", "trades"): 7,
}
# Windowed exchanges whose window can still span several pages (Bybit: 50-100 records per page).
PAGED_WINDOWS = {"bybit"}
# How far back an API serves data at all, in days (Bybit says 2 years; stay clear of the edge).
MAX_DAYS = {("bybit", "trades"): 720}

# Wallets summed into the balance: the main (trading) account, then the funding wallet, where
# OKX and Binance deposits often land. Earn products are added separately (see EARN below).
EXTRA_BALANCE_ACCOUNTS = ({"type": "funding"},)

# Coins valued at 1 USD; everything else is priced from its <coin>/USDT ticker.
USD_COINS = {"USDT", "USDC", "FDUSD", "USD", "DAI", "TUSD", "BUSD", "USDE", "PYUSD"}

# Renamed coins, old ticker -> new (Binance swapped TON to GRAM 1:1 on 2026-07-01). History under
# the old ticker is shown under the new one, and the old ticker's price is ignored.
COIN_ALIASES = {"TON": "GRAM"}
OLD_TICKERS = {
    new: [old for old, n in COIN_ALIASES.items() if n == new] for new in COIN_ALIASES.values()
}


# After a swap, OKX renames the old coin's instruments to <NEW>OFF<date + n>: TON-USDT orders now
# read GRAMOFF2026061601-USDT. That is the old coin, so it folds under the new ticker.
OKX_SWAPPED = re.compile(r"^([A-Z0-9]+?)OFF\d{8,}$")


def canonical(coin: str | None) -> str | None:
    if coin and (m := OKX_SWAPPED.match(coin)):
        coin = m.group(1)
    return COIN_ALIASES.get(coin, coin)


EXCHANGES = ("binance", "okx", "bybit")
NEEDS_PASSPHRASE = {"okx"}  # OKX keys come with a passphrase, passed to ccxt as `password`

# exchange -> (key env, secret env, passphrase env): only for `make import-keys` (app.cli).
ENV_CREDENTIALS = {
    "binance": ("BINANCE_API_KEY", "BINANCE_API_SECRET", None),
    "okx": ("OKX_API_KEY", "OKX_API_SECRET", "OKX_API_PASSPHRASE"),
    "bybit": ("BYBIT_API_KEY", "BYBIT_API_SECRET", None),
}


def make_client(name: str, api_key: str, secret: str, passphrase: str | None = None):
    """A ccxt client for one user's read-only key."""
    config = {
        "apiKey": api_key,
        "secret": secret,
        "enableRateLimit": True,
        # Spot, not futures: ccxt's Bybit client defaults to "swap" for trades and tickers.
        "options": {"defaultType": "spot"},
    }
    if passphrase:
        config["password"] = passphrase
    return getattr(ccxt, name)(config)


# --- read-only check -----------------------------------------------------------

# Binance restriction flags that only allow reading. Every other flag that is on (trading,
# withdrawals, transfers, and any flag Binance adds later) refuses the key: an allowlist, not a
# denylist, so an unknown permission fails closed.
BINANCE_READ_FLAGS = {"enableReading", "enableFixReadOnly", "ipRestrict"}
UNVERIFIED = "permissions not reported"


class NotReadOnly(Exception):
    """The API key can do more than read: refused, so this app can never trade or withdraw."""


def _on(value) -> bool:
    return value is True or str(value).lower() == "true"


def write_permissions(name: str, ex) -> list[str]:
    """What the key may do beyond reading, as the exchange reports it (empty = read-only).
    Fails closed: an answer that doesn't positively say "read-only" is a permission problem."""
    if name == "binance":
        r = ex.sapi_get_account_apirestrictions() or {}
        if not _on(r.get("enableReading")):
            return [UNVERIFIED]
        return sorted(k for k, v in r.items() if _on(v) and k not in BINANCE_READ_FLAGS)
    if name == "okx":
        data = (ex.private_get_account_config() or {}).get("data") or [{}]
        perm = str(data[0].get("perm") or "")
        return [] if perm == "read_only" else [perm or UNVERIFIED]
    if name == "bybit":
        result = (ex.private_get_v5_user_query_api() or {}).get("result") or {}
        if "readOnly" not in result:
            return [UNVERIFIED]
        return [] if str(result["readOnly"]) == "1" else ["read & write"]
    raise ValueError(f"unknown exchange {name}")


def ensure_read_only(name: str, ex) -> None:
    extra = write_permissions(name, ex)
    if extra:
        raise NotReadOnly(
            f"this {name} key is not read-only ({', '.join(extra)}): "
            "create a key with read permission only"
        )


def check_key(name: str, ex) -> None:
    """Before storing a key: it must work (one balance call) and be read-only."""
    ex.fetch_balance()
    ensure_read_only(name, ex)


# --- normalization -----------------------------------------------------------


def _fee(item: dict) -> tuple[float | None, str | None]:
    fee = item.get("fee") or {}
    return fee.get("cost"), canonical(fee.get("currency"))


def normalize_transfer(exchange: str, kind: str, t: dict) -> dict | None:
    """None for a transfer with neither id nor txid (some pending/internal ones): there is no
    stable key to store it under. It is picked up once the exchange assigns one."""
    ref = t.get("id") or t.get("txid")
    if not ref:
        log.warning("%s %s without id or txid skipped", exchange, kind)
        return None
    fee, fee_coin = _fee(t)
    return {
        "id": f"{exchange}:{kind}:{ref}",
        "exchange": exchange,
        "type": kind,  # deposit | withdrawal
        "coin": canonical(t.get("currency")),
        "amount": float(t.get("amount") or 0),
        "price": None,
        "quote": None,
        "cost": None,
        "fee": fee,
        "fee_coin": fee_coin,
        "status": t.get("status"),  # ok | pending | failed | canceled
        "network": t.get("network"),
        "txid": t.get("txid"),
        "timestamp": t.get("timestamp"),
    }


def normalize_trade(exchange: str, t: dict) -> dict | None:
    symbol = t.get("symbol") or ""
    if "/" not in symbol or ":" in symbol:  # spot only; skip derivatives
        return None
    base, quote = (canonical(c) for c in symbol.split("/"))
    fee, fee_coin = _fee(t)
    return {
        "id": f"{exchange}:trade:{t.get('id')}",
        "exchange": exchange,
        "type": t.get("side"),  # buy | sell
        "coin": base,
        "amount": float(t.get("amount") or 0),
        "price": t.get("price"),
        "quote": quote,
        "cost": t.get("cost"),
        "fee": fee,
        "fee_coin": fee_coin,
        "status": "ok",
        "network": None,
        "txid": None,
        "timestamp": t.get("timestamp"),
    }


# --- fetching ----------------------------------------------------------------


def _paginated(fn, *args, **kwargs):
    """Let ccxt page through the request; fall back to one plain call if it can't."""
    params = kwargs.pop("params", {})
    try:
        return fn(*args, **kwargs, params={**params, "paginate": True, "paginationCalls": 100})
    except ccxt.AuthenticationError:
        raise
    except ccxt.BaseError as exc:
        log.warning("paginated %s failed (%s), retrying unpaginated", fn.__name__, exc)
        return fn(*args, **kwargs, params=params)


def fetch_history(name: str, kind: str, fn, since: int, now: int) -> list[dict]:
    """Every record in [since, now], however the exchange limits its time ranges."""
    window = WINDOW_DAYS.get((name, kind))
    if window is None:
        # No time-range limit (OKX): page backwards from now, 100 per page (OKX's maximum).
        items = _paginated(fn, None, params={"maxEntriesPerRequest": 100})
    else:
        since = max(since, now - MAX_DAYS.get((name, kind), 10**6) * DAY_MS)
        step = window * DAY_MS
        items = []
        for start in range(since, now, step):
            end = min(start + step - 1, now)
            if name in PAGED_WINDOWS:
                items += _paginated(fn, None, since=start, params={"until": end})
            else:  # one call holds a whole window (Binance: up to 1000 records)
                items += fn(None, since=start, params={"until": end})
    return [i for i in items if (i.get("timestamp") or 0) >= since]


def _binance_trades(ex: ccxt.Exchange, coins: set[str]) -> list[dict]:
    ex.load_markets()
    trades = []
    # A renamed coin's trades live under its old pairs too (GRAM held -> search TON/USDT as well).
    for coin in sorted(coins | {old for c in coins for old in OLD_TICKERS.get(c, [])}):
        for quote in BINANCE_QUOTES:
            symbol = f"{coin}/{quote}"
            if symbol not in ex.markets:
                continue
            from_id = 0
            while True:  # walk the full history by trade id, 1000 at a time
                page = ex.fetch_my_trades(symbol, limit=1000, params={"fromId": from_id})
                trades += page
                if len(page) < 1000:
                    break
                from_id = int(page[-1]["id"]) + 1
    return trades


OKX_ORDERS_PAGE = 100  # OKX's maximum


def _okx_orders(ex: ccxt.Exchange) -> list[dict]:
    """OKX spot trades, one per order, from the order archive: it reaches back months further than
    fills (fetch_my_trades only serves the last 90 days), so it is read in full on every sync and
    older trades are picked up even after the first sync. Returned ccxt-trade shaped."""
    trades, after = [], None
    while True:
        params = {"instType": "SPOT", "limit": str(OKX_ORDERS_PAGE)}
        if after:
            params["after"] = after
        page = ex.private_get_trade_orders_history_archive(params).get("data") or []
        for o in page:
            size = float(o.get("accFillSz") or 0)
            if size <= 0:  # canceled before any fill
                continue
            price = float(o.get("avgPx") or 0) or None
            fee = abs(float(o["fee"])) if o.get("fee") not in (None, "") else None
            base, quote = o["instId"].split("-")[:2]
            trades.append(
                {
                    "id": f"ord:{o['ordId']}",
                    "symbol": f"{base}/{quote}",
                    "side": o["side"],
                    "amount": size,
                    "price": price,
                    "cost": size * price if price else None,
                    "timestamp": int(o.get("fillTime") or o.get("uTime") or o["cTime"]),
                    "fee": {"cost": fee, "currency": o.get("feeCcy")} if fee else None,
                }
            )
        if len(page) < OKX_ORDERS_PAGE:
            return trades
        after = page[-1]["ordId"]


def _balances(ex: ccxt.Exchange, warnings: list[str]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for i, params in enumerate(({}, *EXTRA_BALANCE_ACCOUNTS)):
        try:
            balance = ex.fetch_balance(params)
        except ccxt.BaseError as exc:
            if i == 0:  # the main account must work: it is also the credentials check
                raise
            warnings.append(f"{params.get('type')} wallet: {exc}")
            continue
        for coin, amount in (balance.get("total") or {}).items():
            if amount:
                totals[coin] = totals.get(coin, 0.0) + float(amount)
    return totals


# --- Earn: no unified ccxt call, so each exchange's own endpoint ----------------------


def _add(out: dict[str, float], rows: list[dict], coin_key: str, amount_key: str) -> None:
    for r in rows:
        amount = float(r.get(amount_key) or 0)
        if amount:
            out[r[coin_key]] = out.get(r[coin_key], 0.0) + amount


def _binance_earn(ex) -> dict[str, float]:
    """Simple Earn: flexible + locked products."""
    out: dict[str, float] = {}
    for fn, amount_key in (
        (ex.sapi_get_simple_earn_flexible_position, "totalAmount"),
        (ex.sapi_get_simple_earn_locked_position, "amount"),
    ):
        page = 1
        while True:
            rows = fn({"size": 100, "current": page}).get("rows") or []
            _add(out, rows, "asset", amount_key)
            if len(rows) < 100:
                break
            page += 1
    return out


def _okx_earn(ex) -> dict[str, float]:
    """Simple Earn (savings) + On-chain Earn / staking orders."""
    out: dict[str, float] = {}
    _add(out, ex.private_get_finance_savings_balance().get("data") or [], "ccy", "amt")
    for order in ex.private_get_finance_staking_defi_orders_active().get("data") or []:
        _add(out, order.get("investData") or [], "ccy", "amt")
    return out


def _bybit_earn(ex) -> dict[str, float]:
    """Flexible Savings + On-chain Earn."""
    out: dict[str, float] = {}
    for category in ("FlexibleSaving", "OnChain"):
        result = ex.private_get_v5_earn_position({"category": category}).get("result") or {}
        _add(out, result.get("list") or [], "coin", "amount")
    return out


EARN = {"binance": _binance_earn, "okx": _okx_earn, "bybit": _bybit_earn}


def usd_prices(ex: ccxt.Exchange) -> dict[str, float]:
    """Current USD price per coin, from the exchange's public <coin>/USDT tickers."""
    prices = {}
    for symbol, ticker in ex.fetch_tickers().items():
        base, _, quote = symbol.partition("/")
        if quote == "USDT" and ticker.get("last") and base not in COIN_ALIASES:
            prices[base] = float(ticker["last"])
    return prices


def day_start(ms: int) -> int:
    return ms - ms % DAY_MS


OHLCV_PAGE = 300  # candles per request: within every exchange's limit (OKX serves 300)


def daily_closes(ex: ccxt.Exchange, coin: str, first: int, last: int) -> dict[int, float] | None:
    """USD close of each UTC day in [first, last] from public <coin>/USDT daily candles, keyed by
    the day's start (ms). A renamed coin is looked up under its old ticker too. None if this
    exchange lists no such market."""
    markets = ex.load_markets()
    symbol = next(
        (s for c in (coin, *OLD_TICKERS.get(coin, [])) if (s := f"{c}/USDT") in markets), None
    )
    if symbol is None:
        return None
    out: dict[int, float] = {}
    since = day_start(first)
    while since <= last:
        rows = ex.fetch_ohlcv(symbol, "1d", since=since, limit=OHLCV_PAGE)
        rows = [r for r in rows if r[0] >= since]
        if not rows:
            # Nothing from here on (e.g. before the coin was listed): skip ahead one page.
            since += OHLCV_PAGE * DAY_MS
            continue
        for ts, _open, _high, _low, close, *_ in rows:
            if ts <= last and close:
                out[day_start(ts)] = float(close)
        since = day_start(rows[-1][0]) + DAY_MS
    return out


def collect(
    name: str, ex: ccxt.Exchange, since: int, now: int, previous: dict[str, float] | None = None
) -> dict:
    """Balances, prices, deposits, withdrawals and spot trades for one exchange.

    `previous` (canonical coin -> balance at the last sync) narrows Binance's per-pair trade
    search to coins whose balance changed or that were transferred: a trade always moves its
    coin's balance. None searches every coin held or transferred.

    Only the balance call is fatal; any other part failing becomes a warning, so one
    rejected request never blanks a whole exchange.
    """
    warnings: list[str] = []
    failed: list[str] = []
    balances = _balances(ex, warnings)

    def attempt(label, empty, fn, *args):
        try:
            return fn(*args)
        except ccxt.PermissionDenied as exc:
            log.warning("%s %s denied: %s", name, label, exc)
            warnings.append(f"{label}: the API key has no read permission for this")
        except ccxt.BaseError as exc:
            log.warning("%s %s failed: %s", name, label, exc)
            warnings.append(f"{label}: {exc}")
        failed.append(label)
        return empty

    earn = attempt("earn", {}, EARN[name], ex)
    if name == "binance":
        # Binance mirrors flexible Earn in the spot wallet as LD<coin>; the Earn API replaces it.
        for coin in earn:
            balances.pop(f"LD{coin}", None)
    for coin, amount in earn.items():
        balances[coin] = balances.get(coin, 0.0) + amount

    prices = attempt("prices", {}, usd_prices, ex)
    deposits = attempt(
        "deposits", [], fetch_history, name, "transfers", ex.fetch_deposits, since, now
    )
    withdrawals = attempt(
        "withdrawals", [], fetch_history, name, "transfers", ex.fetch_withdrawals, since, now
    )
    if name == "binance":
        transferred = {t["currency"] for t in deposits + withdrawals}
        if previous is None:
            coins = set(balances) | transferred
        else:
            current: dict[str, float] = {}
            for coin, amount in balances.items():
                current[canonical(coin)] = current.get(canonical(coin), 0.0) + amount
            changed = {
                c
                for c in set(current) | set(previous)
                if abs(current.get(c, 0.0) - previous.get(c, 0.0))
                > 1e-9 * max(1.0, current.get(c, 0.0))
            }
            coins = changed | {canonical(c) for c in transferred}
        trades = attempt("trades", [], _binance_trades, ex, coins)
        trades = [t for t in trades if (t.get("timestamp") or 0) >= since]
    elif name == "okx":
        trades = attempt("trades", [], _okx_orders, ex)
    else:
        trades = attempt(
            "trades", [], fetch_history, name, "trades", ex.fetch_my_trades, since, now
        )

    txs = [n for t in deposits if (n := normalize_transfer(name, "deposit", t))]
    txs += [n for t in withdrawals if (n := normalize_transfer(name, "withdrawal", t))]
    txs += [n for t in trades if (n := normalize_trade(name, t))]
    merged: dict[str, float] = {}
    for coin, amount in balances.items():  # fold any old-ticker balance into the new ticker
        merged[canonical(coin)] = merged.get(canonical(coin), 0.0) + amount
    return {
        "balances": merged,  # wallets + earn
        "earn": {canonical(c): a for c, a in earn.items()},
        "prices": prices,
        "transactions": txs,
        "warnings": warnings,
        "failed": failed,  # labels of the parts that failed
    }


def history_start(now_ms: int | None = None) -> int:
    days = int(os.getenv("HISTORY_DAYS", "1825"))
    return (now_ms or int(time.time() * 1000)) - days * DAY_MS
