"""Background job: `python -m app.worker` syncs every user every SYNC_INTERVAL_MINUTES.

Runs as its own container, so the API can run several workers without each starting a scheduler.
A round starts every interval (or right after the previous one, if a round took longer). Between
rounds it prunes expired login tokens and old rate-limit records. Stops cleanly on SIGTERM.
"""

import logging
import os
import signal
import threading
import time

from sqlalchemy import delete

from app import db, security, sync
from app.db import AuthAttempt, AuthToken

log = logging.getLogger("app.worker")

ATTEMPT_RETENTION_MS = 24 * 3600 * 1000


def interval_seconds() -> float:
    return float(os.getenv("SYNC_INTERVAL_MINUTES", "15")) * 60


def prune(now: int | None = None) -> None:
    now = now or db.now_ms()
    with db.SessionLocal() as s, s.begin():
        s.execute(delete(AuthToken).where(AuthToken.created_at < now - security.token_ttl_ms()))
        s.execute(delete(AuthAttempt).where(AuthAttempt.at < now - ATTEMPT_RETENTION_MS))


def run(stop: threading.Event) -> None:
    interval = interval_seconds()
    concurrency = int(os.getenv("SYNC_CONCURRENCY", "2"))
    if interval <= 0:
        log.info("SYNC_INTERVAL_MINUTES is 0: background sync is off")
        stop.wait()
        return
    log.info("background sync every %.0f min, %d users at a time", interval / 60, concurrency)
    while not stop.is_set():
        started = time.monotonic()
        try:
            counts = sync.sync_round(concurrency)
            prune()
            log.info("sync round done in %.0fs: %s", time.monotonic() - started, counts)
        except Exception:  # the database may be briefly away: try again next round
            log.exception("sync round failed")
        stop.wait(max(5.0, interval - (time.monotonic() - started)))


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    security.check_secret()
    db.configure()
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    run(stop)
    log.info("worker stopped")


if __name__ == "__main__":
    main()
