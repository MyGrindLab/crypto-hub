"""Builds one user's dashboard payload from the database: statuses, per-coin summary, history."""

import logging
from collections import defaultdict

from sqlalchemy import select

from app import db, exchanges
from app.db import TX_FIELDS, ApiKey, Balance, Price, PriceHistory, Snapshot, SyncState, Transaction

log = logging.getLogger(__name__)

# Which summary column each transaction type adds to.
COLUMN = {"deposit": "deposited", "withdrawal": "withdrawn", "buy": "bought", "sell": "sold"}
# A withdrawal matched to a deposit on another of the user's exchanges is a move, not money in/out.
MOVED_COLUMN = {"deposit": "moved_in", "withdrawal": "moved_out"}
COUNTED_STATUSES = {"ok", None}  # pending / failed / canceled transfers don't move totals
DEAD_STATUSES = {"failed", "canceled"}
# Fallback matching when a side has no on-chain txid: the deposit lands within this time after the
# withdrawal, for the withdrawn amount (minus the fee, if the exchange reports it gross).
ARRIVAL_MS = 12 * 3600 * 1000
CLOCK_SKEW_MS = 10 * 60 * 1000
AMOUNT_TOLERANCE = 0.002  # relative
# Additive per-(exchange, coin) fields, merged across exchanges in the UI. Realized P&L comes from
# the cost ledger below; `avg_cost` (not additive) is the same on every row of a coin.
FIELDS = (
    "balance",
    "earn",
    "deposited",
    "withdrawn",
    "bought",
    "sold",
    "buy_usd",
    "buy_usd_qty",
    "sell_usd",
    "sell_usd_qty",
    "trades",
    "moved_in",
    "moved_out",
    "realized_usd",  # profit of the sells on this exchange, against the cost at the time
    "realized_qty",  # amount sold with a known cost (realized_usd covers this much)
)
DUST = 1e-12
# Same-millisecond records: what comes in is counted before what goes out.
INFLOW_FIRST = {"deposit": 0, "buy": 0, "withdrawal": 1, "sell": 1}


class Rates:
    """USD price of a coin on a given day: the daily close from `price_history`; within the last
    two days (candle not closed or not fetched yet) the current price; else None."""

    def __init__(
        self, history: dict[tuple[str, int], float | None], prices: dict[str, float], now: int
    ):
        self.history, self.prices, self.now = history, prices, now

    def at(self, coin: str | None, ts: int | None) -> float | None:
        if coin is None:
            return None
        if coin in exchanges.USD_COINS:
            return 1.0
        if ts is not None:
            price = self.history.get((coin, exchanges.day_start(ts)))
            if price:
                return price
            if self.now - ts < 2 * exchanges.DAY_MS:
                return self.prices.get(coin)
        return None


def _txid(tx: dict) -> str:
    return (tx["txid"] or "").strip().lower()


def _amounts_match(w: dict, d: dict) -> bool:
    fee = w["fee"] if w["fee"] and w["fee_coin"] in (None, w["coin"]) else 0.0
    slack = fee + AMOUNT_TOLERANCE * w["amount"]
    return w["amount"] - slack <= d["amount"] <= w["amount"] + AMOUNT_TOLERANCE * w["amount"]


def match_transfers(transactions: list[dict]) -> int:
    """Pair withdrawals with deposits on another of the user's exchanges; sets `counterpart`.

    First by on-chain txid (the same hash on both sides), then, if either side has no txid, by
    coin + amount + arrival within ARRIVAL_MS, closest in time first. Each deposit pairs once.
    Returns the number of pairs.
    """
    for tx in transactions:
        tx["counterpart"] = None
    live = [t for t in transactions if t["status"] not in DEAD_STATUSES and t["timestamp"]]
    withdrawals = [t for t in live if t["type"] == "withdrawal"]
    withdrawals.sort(key=lambda t: t["timestamp"])
    deposits = [t for t in live if t["type"] == "deposit"]
    by_txid = {_txid(d): d for d in deposits if _txid(d)}

    def pair(w: dict, d: dict) -> None:
        w["counterpart"], d["counterpart"] = d["exchange"], w["exchange"]

    pairs = 0
    for w in withdrawals:
        d = by_txid.get(_txid(w)) if _txid(w) else None
        if d and d["exchange"] != w["exchange"] and d["coin"] == w["coin"] and not d["counterpart"]:
            pair(w, d)
            pairs += 1
    for w in withdrawals:
        if w["counterpart"]:
            continue
        candidates = [
            d
            for d in deposits
            if not d["counterpart"]
            and d["exchange"] != w["exchange"]
            and d["coin"] == w["coin"]
            and not (_txid(w) and _txid(d))  # both hashes known and different: not this pair
            and -CLOCK_SKEW_MS <= d["timestamp"] - w["timestamp"] <= ARRIVAL_MS
            and _amounts_match(w, d)
        ]
        if candidates:
            pair(w, min(candidates, key=lambda d: abs(d["timestamp"] - w["timestamp"])))
            pairs += 1
    return pairs


def usd_value(tx: dict, rates: Rates) -> float | None:
    """USD value of a trade. A non-USD quote (BTC, EUR, ...) is converted at its price on the
    trade's day; only if that day's price is unknown, at today's (an approximation)."""
    if tx["cost"] is None:
        return None
    rate = rates.at(tx["quote"], tx["timestamp"]) or rates.prices.get(tx["quote"])
    return float(tx["cost"]) * rate if rate else None


def fee_usd(tx: dict, rates: Rates) -> float:
    """USD value of a trade fee paid in the quote or a third coin (BNB). A fee paid in the traded
    coin is not money: it shrinks the amount instead (see `cost_ledger`)."""
    fee, coin = tx["fee"], tx["fee_coin"]
    if not fee or coin is None or coin == tx["coin"]:
        return 0.0
    rate = rates.at(coin, tx["timestamp"]) or rates.prices.get(coin)
    return fee * rate if rate else 0.0


def cost_ledger(
    transactions: list[dict], rates: Rates
) -> tuple[dict[str, float | None], dict[tuple[str, str], list[float]]]:
    """Average cost per coin, walked in time order across all of the user's exchanges.

    A buy adds its USD cost (+ fee); a deposit from outside adds its amount at that day's price;
    a sell books (proceeds - fee) - average cost x amount, then removes the coins at average cost,
    as does a withdrawal to outside. Moves between the user's own exchanges change nothing. Coins
    whose cost is unknown (no USD value, no price for the day) never enter, so a sell of more than
    the known position only books P&L on the known part.

    Returns (coin -> average cost of what is held now, or None) and
    ((exchange, coin) -> [realized USD, amount it covers]) for the sells on each exchange.
    """
    by_coin: dict[str, list[dict]] = defaultdict(list)
    for tx in transactions:
        if (
            tx["status"] in COUNTED_STATUSES
            and tx["type"] in COLUMN
            and tx["timestamp"] is not None
            and not tx.get("counterpart")
        ):
            by_coin[tx["coin"]].append(tx)

    avg: dict[str, float | None] = {}
    realized: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0])
    for coin, txs in by_coin.items():
        qty = cost = 0.0
        for tx in sorted(txs, key=lambda t: (t["timestamp"], INFLOW_FIRST[t["type"]])):
            amount, kind = tx["amount"], tx["type"]
            base_fee = tx["fee"] if tx["fee"] and tx["fee_coin"] == coin else 0.0
            if kind == "buy":
                if tx["cost_usd"] is None:
                    continue
                qty += amount - base_fee
                cost += tx["cost_usd"] + fee_usd(tx, rates)
            elif kind == "deposit":
                price = rates.at(coin, tx["timestamp"])
                if price is None:
                    continue
                qty += amount
                cost += amount * price
            else:
                unit = cost / qty if qty > 0 else 0.0
                known = min(amount, qty)
                if kind == "sell" and tx["cost_usd"] is not None and known > 0:
                    proceeds = (tx["cost_usd"] - fee_usd(tx, rates)) * known / amount
                    r = realized[(tx["exchange"], coin)]
                    r[0] += proceeds - unit * known
                    r[1] += known
                out = min(qty, amount + base_fee)
                qty -= out
                cost -= unit * out
            if qty <= DUST:
                qty = cost = 0.0
        avg[coin] = cost / qty if qty > 0 else None
    return avg, realized


def summarize(
    transactions: list[dict],
    balances: dict[str, dict[str, float]],
    earn: dict[str, dict[str, float]],
    rates: Rates,
) -> list[dict]:
    """One row per (exchange, coin) of additive totals, plus the coin's average cost."""
    rows: dict[tuple[str, str], dict] = defaultdict(dict)

    def row(exchange: str, coin: str) -> dict:
        r = rows[(exchange, coin)]
        if not r:
            r.update(exchange=exchange, coin=coin, **dict.fromkeys(FIELDS, 0.0))
        return r

    for tx in transactions:
        if tx["status"] not in COUNTED_STATUSES or tx["type"] not in COLUMN:
            continue
        r = row(tx["exchange"], tx["coin"])
        column = MOVED_COLUMN[tx["type"]] if tx.get("counterpart") else COLUMN[tx["type"]]
        r[column] += tx["amount"]
        if tx["type"] in ("buy", "sell"):
            r["trades"] += 1
            usd = tx["cost_usd"]
            if usd is not None:  # averages only use trades with a known USD value
                r[f"{tx['type']}_usd"] += usd
                r[f"{tx['type']}_usd_qty"] += tx["amount"]

    for exchange, coins in balances.items():
        for coin, amount in coins.items():
            row(exchange, coin)["balance"] = amount
    for exchange, coins in earn.items():
        for coin, amount in coins.items():
            row(exchange, coin)["earn"] = amount  # already included in balance

    avg, realized = cost_ledger(transactions, rates)
    for (exchange, coin), (usd, qty) in realized.items():
        r = row(exchange, coin)
        r["realized_usd"], r["realized_qty"] = usd, qty
    for r in rows.values():
        r["avg_cost"] = avg.get(r["coin"])

    return sorted(rows.values(), key=lambda r: (r["coin"], r["exchange"]))


def build_dashboard(user_id: int, syncing: bool = False) -> dict:
    """Everything the UI shows for one user, read from the database (no exchange calls)."""
    with db.SessionLocal() as s:
        keys = {k.exchange for k in s.scalars(select(ApiKey).where(ApiKey.user_id == user_id))}
        states = {
            st.exchange: st
            for st in s.scalars(select(SyncState).where(SyncState.user_id == user_id))
        }
        prices = {p.coin: p.price for p in s.scalars(select(Price))}
        balances: dict[str, dict[str, float]] = defaultdict(dict)
        earn: dict[str, dict[str, float]] = defaultdict(dict)
        for b in s.scalars(select(Balance).where(Balance.user_id == user_id)):
            balances[b.exchange][b.coin] = b.balance
            if b.earn:
                earn[b.exchange][b.coin] = b.earn
        rows = s.scalars(
            select(Transaction)
            .where(Transaction.user_id == user_id)
            .order_by(Transaction.timestamp.desc())
        )
        transactions = [{f: getattr(t, f) for f in TX_FIELDS} for t in rows]
        for t in transactions:  # rows stored before fees were mapped to a renamed coin's new ticker
            t["fee_coin"] = exchanges.canonical(t["fee_coin"])
        coins = {c for t in transactions for c in (t["coin"], t["quote"], t["fee_coin"]) if c}
        history = {
            (h.coin, h.day): h.price
            for h in s.scalars(select(PriceHistory).where(PriceHistory.coin.in_(coins)))
        }
        snapshots = [
            {"timestamp": p.timestamp, "value": p.value_usd}
            for p in s.scalars(
                select(Snapshot).where(Snapshot.user_id == user_id).order_by(Snapshot.timestamp)
            )
        ]

    status = []
    for name in exchanges.EXCHANGES:
        st = states.get(name)
        if st is None:
            state = "pending" if name in keys else "not_configured"
            status.append(
                {"name": name, "state": state, "error": None, "warnings": [], "last_sync": None}
            )
        else:
            status.append(
                {
                    "name": name,
                    "state": st.state,
                    "error": st.error,
                    "warnings": st.warnings or [],
                    "last_sync": st.last_run_at,
                }
            )

    prices.update(dict.fromkeys(exchanges.USD_COINS, 1.0))
    rates = Rates(history, prices, db.now_ms())
    for tx in transactions:
        tx["cost_usd"] = usd_value(tx, rates) if tx["type"] in ("buy", "sell") else None
    match_transfers(transactions)
    return {
        "generated_at": db.now_ms(),
        "syncing": syncing,
        "exchanges": status,
        "prices": prices,
        "usd_coins": sorted(exchanges.USD_COINS),
        "summary": summarize(transactions, balances, earn, rates),
        "transactions": transactions,
        "snapshots": snapshots,
    }
