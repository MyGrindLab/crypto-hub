"""Pulls each user's exchange data into the database: once in full, then incrementally.

The first sync of an exchange walks the whole history (HISTORY_DAYS); later ones fetch from where
the last complete sync ended, minus an overlap, or from the oldest still-pending transfer, so late
status changes (pending -> ok) are picked up. Records are upserted by id: history the exchange no
longer serves stays in the database.
"""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from sqlalchemy import delete, func, select, text
from sqlalchemy.dialects.postgresql import insert

from app import dashboard, db, exchanges, security
from app.db import ApiKey, Balance, Price, PriceHistory, Snapshot, SyncState, Transaction

log = logging.getLogger(__name__)

OVERLAP_MS = 7 * exchanges.DAY_MS
# Binance trades are searched per pair; between full scans only coins whose balance moved are
# searched. The daily full scan catches a coin bought and sold back to the same balance.
FULL_SCAN_MS = exchanges.DAY_MS
HISTORY_PARTS = {"deposits", "withdrawals", "trades"}  # if one failed, history is not complete
# One value point per hour is plenty for the chart: syncs within the hour update the latest point.
SNAPSHOT_EVERY_MS = 3600 * 1000
# Postgres advisory lock (namespace, user_id): one sync per user across the API and the worker.
LOCK_NAMESPACE = 7301
# A day no exchange had a price for is asked again after this long: an exchange connected since may.
GAP_RETRY_MS = 7 * exchanges.DAY_MS

_running: set[int] = set()
_again: set[int] = set()  # users whose keys changed during a running sync
_lock = threading.Lock()


def clients_for(session, user_id: int) -> dict:
    clients = {}
    for k in session.scalars(select(ApiKey).where(ApiKey.user_id == user_id)):
        clients[k.exchange] = exchanges.make_client(
            k.exchange,
            security.decrypt(k.api_key),
            security.decrypt(k.secret),
            security.decrypt(k.passphrase),
        )
    return clients


def _checked_collect(name, ex, *args):
    """Re-check the key on every sync: permissions can be widened after the key was saved."""
    exchanges.ensure_read_only(name, ex)
    return exchanges.collect(name, ex, *args)


def portfolio_value(session, user_id: int) -> float:
    prices = {p.coin: p.price for p in session.scalars(select(Price))}
    prices.update(dict.fromkeys(exchanges.USD_COINS, 1.0))
    rows = session.scalars(select(Balance).where(Balance.user_id == user_id))
    return sum(b.balance * prices.get(b.coin, 0.0) for b in rows)


@contextmanager
def user_lock(user_id: int, wait: bool):
    """Hold the user's sync lock for the block; yields False if `wait` is off and it is taken.
    Session-level advisory lock on its own autocommit connection: released on unlock or if the
    process dies (the connection closes), so a crash never leaves a user locked."""
    with db.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        args = {"ns": LOCK_NAMESPACE, "uid": user_id}
        if wait:
            conn.execute(text("SELECT pg_advisory_lock(:ns, :uid)"), args)
            got = True
        else:
            got = conn.scalar(text("SELECT pg_try_advisory_lock(:ns, :uid)"), args)
        try:
            yield got
        finally:
            if got:
                conn.execute(text("SELECT pg_advisory_unlock(:ns, :uid)"), args)


def sync_user(
    user_id: int, clients: dict | None = None, now: int | None = None, wait: bool = True
) -> bool:
    """Sync one user under their lock. With wait=False, skip (False) if a sync is running."""
    with user_lock(user_id, wait) as got:
        if got:
            _sync_user(user_id, clients, now)
        return bool(got)


def _sync_user(user_id: int, clients: dict | None, now: int | None) -> None:
    """Fetch every exchange of one user in parallel, then store the results in one transaction."""
    now = now or db.now_ms()
    from_keys = clients is None  # real run: one client per stored key (tests pass fakes)
    with db.SessionLocal() as s:
        clients = clients_for(s, user_id) if clients is None else clients
        states = {
            st.exchange: st
            for st in s.scalars(select(SyncState).where(SyncState.user_id == user_id))
        }
        held: dict[str, dict[str, float]] = {}
        for b in s.scalars(select(Balance).where(Balance.user_id == user_id)):
            held.setdefault(b.exchange, {})[b.coin] = b.balance
        pending = dict(
            s.execute(
                select(Transaction.exchange, func.min(Transaction.timestamp))
                .where(Transaction.user_id == user_id, Transaction.status == "pending")
                .group_by(Transaction.exchange)
            ).all()
        )
    if not clients:
        return

    def since(name: str) -> int:
        st = states.get(name)
        if not (st and st.history_until):
            return exchanges.history_start(now)
        return min(st.history_until - OVERLAP_MS, pending.get(name) or now)

    def full_scan(name: str) -> bool:
        st = states.get(name)
        return not (st and st.full_scan_at and now - st.full_scan_at < FULL_SCAN_MS)

    with ThreadPoolExecutor(max_workers=len(clients)) as pool:
        futures = {
            n: pool.submit(
                _checked_collect,
                n,
                ex,
                since(n),
                now,
                None if full_scan(n) else held.get(n, {}),
            )
            for n, ex in clients.items()
        }
        results = {}
        for name, future in futures.items():
            try:
                results[name] = future.result()
            except Exception as exc:  # one exchange failing must not hide the others
                log.exception("%s sync failed for user %s", name, user_id)
                results[name] = exc

    with db.SessionLocal() as s, s.begin():
        if from_keys:
            # A key removed while we fetched must not get its balances written back. FOR SHARE
            # makes a concurrent delete_key wait until this transaction commits, then remove them.
            live = set(
                s.scalars(
                    select(ApiKey.exchange)
                    .where(ApiKey.user_id == user_id)
                    .with_for_update(read=True)
                )
            )
            results = {n: r for n, r in results.items() if n in live}
        seen_prices: set[str] = set()
        for name in exchanges.EXCHANGES:  # fixed order: the first exchange quoting a coin wins
            if name not in results:
                continue
            result = results[name]
            st = s.get(SyncState, (user_id, name)) or SyncState(user_id=user_id, exchange=name)
            st.last_run_at = now
            if isinstance(result, Exception):
                st.state, st.error, st.warnings = "error", f"{type(result).__name__}: {result}", []
                s.merge(st)
                continue  # keep the data from the last good sync

            # Rows stored before id-less transfers were skipped all collapsed onto one "None" id.
            s.execute(
                delete(Transaction).where(
                    Transaction.user_id == user_id,
                    Transaction.id.in_([f"{name}:deposit:None", f"{name}:withdrawal:None"]),
                )
            )
            if name == "okx" and "trades" not in result["failed"]:
                # OKX trades were stored per fill ("okx:trade:<fill id>"); now one per order
                # ("okx:trade:ord:<order id>"). Drop the fill rows the order archive now covers.
                times = [
                    t["timestamp"]
                    for t in result["transactions"]
                    if t["id"].startswith("okx:trade:ord:")
                ]
                if times:
                    s.execute(
                        delete(Transaction).where(
                            Transaction.user_id == user_id,
                            Transaction.id.like("okx:trade:%"),
                            Transaction.id.not_like("okx:trade:ord:%"),
                            Transaction.timestamp >= min(times),
                        )
                    )
            for tx in result["transactions"]:
                s.merge(Transaction(user_id=user_id, **tx))
            s.execute(delete(Balance).where(Balance.user_id == user_id, Balance.exchange == name))
            earn = result["earn"]
            for coin, amount in result["balances"].items():
                if amount:
                    s.add(
                        Balance(
                            user_id=user_id,
                            exchange=name,
                            coin=coin,
                            balance=amount,
                            earn=earn.get(coin, 0.0),
                        )
                    )
            for coin, price in result["prices"].items():
                if coin not in seen_prices:
                    seen_prices.add(coin)
                    # Upsert: prices are shared, another user's sync may write the same coin.
                    s.execute(
                        insert(Price)
                        .values(coin=coin, price=price, updated_at=now)
                        .on_conflict_do_update(
                            index_elements=[Price.coin], set_={"price": price, "updated_at": now}
                        )
                    )
            st.state, st.error, st.warnings = "ok", None, result["warnings"]
            if not HISTORY_PARTS & set(result["failed"]):
                st.history_until = now
                if full_scan(name) and "trades" not in result["failed"]:
                    st.full_scan_at = now
            s.merge(st)

    try:
        fill_price_history(user_id, clients, now)
    except Exception:  # P&L falls back to today's prices; never fail the sync over it
        log.exception("price history failed for user %s", user_id)

    with db.SessionLocal() as s, s.begin():
        value = portfolio_value(s, user_id)
        last = s.scalars(
            select(Snapshot)
            .where(Snapshot.user_id == user_id)
            .order_by(Snapshot.timestamp.desc())
            .limit(1)
        ).first()
        if last and last.timestamp // SNAPSHOT_EVERY_MS == now // SNAPSHOT_EVERY_MS:
            last.timestamp, last.value_usd = now, value  # same hour: move the point
        else:
            s.add(Snapshot(user_id=user_id, timestamp=now, value_usd=value))


def needed_prices(transactions) -> dict[str, set[int]]:
    """coin -> UTC days whose USD price the cost-basis ledger (dashboard.py) needs: the quote of a
    non-USD trade, a fee paid in a third coin, and the coin of a deposit."""
    need: dict[str, set[int]] = {}

    def add(coin, ts):
        if coin and ts and coin not in exchanges.USD_COINS:
            need.setdefault(coin, set()).add(exchanges.day_start(ts))

    for t in transactions:
        if t.status not in dashboard.COUNTED_STATUSES:
            continue
        if t.type == "deposit":
            add(t.coin, t.timestamp)
        elif t.type in ("buy", "sell"):
            add(t.quote, t.timestamp)
            fee_coin = exchanges.canonical(t.fee_coin)
            if t.fee and fee_coin not in (t.coin, t.quote):
                add(fee_coin, t.timestamp)
    return need


def fill_price_history(user_id: int, clients: dict, now: int) -> None:
    """Fetch the daily prices this user's history needs and the shared table lacks. Today is left
    out: its candle is not closed (the current price stands in). Days no exchange has a candle for
    are stored as NULL, and asked again only after GAP_RETRY_MS, not on every sync."""
    today = exchanges.day_start(now)
    with db.SessionLocal() as s:
        txs = s.scalars(select(Transaction).where(Transaction.user_id == user_id)).all()
        need = needed_prices(txs)
        missing: dict[str, set[int]] = {}
        for coin, days in need.items():
            days = {d for d in days if d < today}
            have = set(
                s.scalars(
                    select(PriceHistory.day).where(
                        PriceHistory.coin == coin,
                        PriceHistory.day.in_(days),
                        PriceHistory.price.is_not(None)
                        | (PriceHistory.checked_at > now - GAP_RETRY_MS),
                    )
                )
            )
            if days - have:
                missing[coin] = days - have
    for coin, days in missing.items():
        closes: dict[int, float] = {}
        left = set(days)
        listed = failed = False
        for name in exchanges.EXCHANGES:  # fixed order; a later exchange fills the earlier's gaps
            if name not in clients or not left:
                continue
            try:
                got = exchanges.daily_closes(clients[name], coin, min(left), max(left))
            except Exception as exc:
                log.warning("%s daily prices for %s failed: %s", name, coin, exc)
                failed = True
                continue
            if got is None:
                continue
            listed = True
            for d, p in got.items():
                closes.setdefault(d, p)
            left -= set(got)
        # A day is only recorded as having no price once every exchange was asked without an error.
        gaps = left if listed and not failed else set()
        rows = [
            {"coin": coin, "day": d, "price": p, "checked_at": now}
            for d, p in closes.items()
            if d < today
        ]
        rows += [{"coin": coin, "day": d, "price": None, "checked_at": now} for d in gaps]
        if not rows:
            continue  # nothing learned (not listed, or every exchange failed): try again next sync
        stmt = insert(PriceHistory).values(rows)
        with db.SessionLocal() as s, s.begin():
            # Shared table, so users' syncs can race: a known price is never replaced by a gap.
            s.execute(
                stmt.on_conflict_do_update(
                    index_elements=[PriceHistory.coin, PriceHistory.day],
                    set_={"price": stmt.excluded.price, "checked_at": stmt.excluded.checked_at},
                    where=PriceHistory.price.is_(None),
                )
            )


def is_syncing(user_id: int) -> bool:
    """True while a sync of this user runs here or in any other process (the worker)."""
    with _lock:
        if user_id in _running:
            return True
    with db.engine.connect() as conn:
        held = conn.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' "
                "AND classid = :ns AND objid = :uid AND objsubid = 2 AND granted)"
            ),
            {"ns": LOCK_NAMESPACE, "uid": user_id},
        )
    return bool(held)


def start_sync(user_id: int) -> bool:
    """Sync in a background thread. If one is already running, queue one more run after it (a key
    saved mid-sync is not in the running sync's clients) and return False."""
    with _lock:
        if user_id in _running:
            _again.add(user_id)
            return False
        _running.add(user_id)

    def run():
        while True:
            try:
                sync_user(user_id)
            except Exception:
                log.exception("sync failed for user %s", user_id)
            with _lock:
                if user_id not in _again:
                    _running.discard(user_id)
                    return
                _again.discard(user_id)

    threading.Thread(target=run, daemon=True, name=f"sync-{user_id}").start()
    return True


def users_with_keys() -> list[int]:
    with db.SessionLocal() as s:
        return sorted(set(s.scalars(select(ApiKey.user_id))))


def sync_round(concurrency: int = 2) -> dict[str, int]:
    """Sync every user that has a key, a few at a time. A user whose sync is already running
    (started from the UI) is skipped this round. Returns counts for the log."""
    counts = {"synced": 0, "skipped": 0, "failed": 0}

    def one(user_id: int) -> str:
        try:
            return "synced" if sync_user(user_id, wait=False) else "skipped"
        except Exception:
            log.exception("scheduled sync failed for user %s", user_id)
            return "failed"

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        for outcome in pool.map(one, users_with_keys()):
            counts[outcome] += 1
    return counts
