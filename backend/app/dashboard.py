"""Builds one user's dashboard payload from the database: statuses, per-coin summary, history."""

import logging
from collections import defaultdict

from sqlalchemy import select

from app import db, exchanges
from app.db import TX_FIELDS, ApiKey, Balance, Price, Snapshot, SyncState, Transaction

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
# Additive per-(exchange, coin) fields. Prices, averages and P&L are derived from these in the UI,
# after rows are merged across exchanges.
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
)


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


def usd_value(tx: dict, prices: dict[str, float]) -> float | None:
    """USD value of a trade. Non-USD quotes (BTC, EUR, ...) use today's price: an approximation."""
    if tx["cost"] is None:
        return None
    if tx["quote"] in exchanges.USD_COINS:
        return float(tx["cost"])
    rate = prices.get(tx["quote"])
    return float(tx["cost"]) * rate if rate else None


def summarize(
    transactions: list[dict],
    balances: dict[str, dict[str, float]],
    earn: dict[str, dict[str, float]],
    prices: dict[str, float],
) -> list[dict]:
    """One row per (exchange, coin) of additive totals."""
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
    for tx in transactions:
        tx["cost_usd"] = usd_value(tx, prices) if tx["type"] in ("buy", "sell") else None
    match_transfers(transactions)
    return {
        "generated_at": db.now_ms(),
        "syncing": syncing,
        "exchanges": status,
        "prices": prices,
        "usd_coins": sorted(exchanges.USD_COINS),
        "summary": summarize(transactions, balances, earn, prices),
        "transactions": transactions,
        "snapshots": snapshots,
    }
