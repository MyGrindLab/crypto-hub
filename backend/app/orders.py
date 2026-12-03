"""A user's open spot orders, fetched live from the exchanges (never stored).

One thread per configured exchange, each re-checking that the key is read-only before fetching.
The response is ready after DEADLINE_S at the latest: an exchange still running then is reported
as timed out (its thread finishes in the background). Results are cached per user for CACHE_TTL_S.
"""

import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait

import ccxt

from app import db, exchanges, sync

log = logging.getLogger(__name__)

DEADLINE_S = 20.0
CACHE_TTL_S = 15.0
# `refresh` is ignored for a payload younger than this: Binance's symbol-less open-orders call
# costs weight 80 of the 6000/min that all users share (per IP).
REFRESH_MIN_S = 5.0

_cache: dict[int, tuple[float, dict]] = {}  # user_id -> (monotonic time stored, payload)
_cache_lock = threading.Lock()
_user_locks: dict[int, threading.Lock] = {}  # one fetch per user at a time


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
        _user_locks.clear()


def _checked_fetch(name: str, ex) -> dict:
    """Fail closed: a key whose permissions were widened after saving is refused."""
    exchanges.ensure_read_only(name, ex)
    return exchanges.fetch_open_orders(name, ex)


def _error_text(name: str, exc: BaseException) -> str:
    if isinstance(exc, exchanges.NotReadOnly):
        return str(exc)
    if isinstance(exc, ccxt.BaseError):
        # The exchange's own message, as save_key shows it: no secrets in it.
        return str(exc)[:300]
    log.error("%s open orders failed", name, exc_info=exc)
    return f"unexpected error ({type(exc).__name__})"


def _fetch_all(clients: dict) -> dict:
    exchange_rows = []
    orders: list[dict] = []
    futures: dict[str, Future] = {}
    if clients:
        # Not a `with` block: its exit waits for every thread, so one hung exchange would hold
        # the response past the deadline.
        pool = ThreadPoolExecutor(max_workers=len(clients), thread_name_prefix="orders")
        try:
            futures = {name: pool.submit(_checked_fetch, name, ex) for name, ex in clients.items()}
            wait(futures.values(), timeout=DEADLINE_S)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    for name in exchanges.EXCHANGES:  # fixed order
        row: dict = {"name": name, "state": "not_configured", "error": None, "warnings": []}
        future = futures.get(name)
        if future is not None:
            if not future.done():
                log.warning("%s open orders timed out", name)
                row.update(state="error", error="timed out")
            elif (exc := future.exception()) is not None:
                row.update(state="error", error=_error_text(name, exc))
            else:
                result = future.result()
                row.update(state="ok", warnings=result["warnings"])
                orders += result["orders"]
        exchange_rows.append(row)

    orders.sort(key=lambda o: (o["timestamp"] is None, -(o["timestamp"] or 0)))
    return {"generated_at": db.now_ms(), "exchanges": exchange_rows, "orders": orders}


def open_orders(user_id: int, clients: dict | None = None, refresh: bool = False) -> dict:
    """The user's open orders on every configured exchange. `clients` (name -> ccxt client)
    defaults to one per stored key; tests pass fakes. `refresh` bypasses the cache, unless the
    cached payload is younger than REFRESH_MIN_S. Concurrent calls for one user wait for the
    running fetch and then get its payload from the cache."""
    with _cache_lock:
        user_lock = _user_locks.setdefault(user_id, threading.Lock())
    with user_lock:
        with _cache_lock:
            hit = _cache.get(user_id)
        if hit is not None:
            age = time.monotonic() - hit[0]
            if age < REFRESH_MIN_S or (not refresh and age < CACHE_TTL_S):
                return hit[1]
        if clients is None:
            with db.SessionLocal() as s:
                clients = sync.clients_for(s, user_id)
        payload = _fetch_all(clients)
        with _cache_lock:
            _cache[user_id] = (time.monotonic(), payload)
        return payload
