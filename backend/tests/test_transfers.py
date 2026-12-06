import threading

from app import sync
from app.dashboard import Rates, match_transfers, summarize

HOUR = 3600 * 1000
T = 1_750_000_000_000


def tx(exchange, kind, amount, ts, txid=None, coin="USDT", fee=None, status="ok", n=[0]):  # noqa: B006
    n[0] += 1
    return {
        "id": f"{exchange}:{kind}:{n[0]}", "exchange": exchange, "type": kind, "coin": coin,
        "amount": amount, "price": None, "quote": None, "cost": None, "cost_usd": None,
        "fee": fee, "fee_coin": coin if fee else None, "status": status, "network": "TRC20",
        "txid": txid, "timestamp": ts,
    }  # fmt: skip


def test_same_txid_on_two_exchanges_is_a_move():
    w = tx("binance", "withdrawal", 100, T, txid="ABC123")
    d = tx("okx", "deposit", 100, T + 2 * HOUR, txid="abc123")
    assert match_transfers([w, d]) == 1
    assert (w["counterpart"], d["counterpart"]) == ("okx", "binance")


def test_without_txid_matches_by_amount_and_arrival_closest_first():
    w = tx("binance", "withdrawal", 100, T, fee=1)
    far = tx("bybit", "deposit", 100, T + 5 * HOUR)
    near = tx("okx", "deposit", 99, T + HOUR)  # fee taken from the amount
    assert match_transfers([w, far, near]) == 1
    assert (w["counterpart"], near["counterpart"], far["counterpart"]) == ("okx", "binance", None)


def test_outside_money_is_not_a_move():
    txs = [
        tx("binance", "withdrawal", 100, T, txid="a"),
        tx("okx", "deposit", 100, T + HOUR, txid="b"),  # different hashes
        tx("okx", "deposit", 50, T + HOUR),  # wrong amount
        tx("bybit", "deposit", 100, T + 2 * 24 * HOUR),  # too late
        tx("bybit", "deposit", 100, T + HOUR, coin="USDC"),  # other coin
        tx("binance", "deposit", 100, T + HOUR),  # same exchange
        tx("okx", "withdrawal", 100, T, status="failed"),
        tx("bybit", "deposit", 100, T + HOUR, status="canceled"),
    ]
    assert match_transfers(txs) == 0
    assert all(t["counterpart"] is None for t in txs)


def test_each_deposit_pairs_once():
    w1 = tx("binance", "withdrawal", 100, T)
    w2 = tx("binance", "withdrawal", 100, T + 1000)
    d = tx("okx", "deposit", 100, T + HOUR)
    assert match_transfers([w1, w2, d]) == 1
    assert (w1["counterpart"], w2["counterpart"]) == ("okx", None)


def test_moves_are_kept_out_of_deposited_and_withdrawn():
    txs = [
        tx("binance", "withdrawal", 100, T, txid="h"),
        tx("okx", "deposit", 100, T + HOUR, txid="h"),
        tx("okx", "deposit", 30, T + 9 * 24 * HOUR),  # from outside
    ]
    match_transfers(txs)
    rows = {r["exchange"]: r for r in summarize(txs, {}, {}, Rates({}, {}, 0))}
    assert (rows["binance"]["withdrawn"], rows["binance"]["moved_out"]) == (0, 100)
    assert (rows["okx"]["deposited"], rows["okx"]["moved_in"]) == (30, 100)


def test_key_saved_during_a_sync_gets_its_own_sync(monkeypatch):
    calls, gate = [], threading.Event()

    def fake_sync(user_id):
        calls.append(user_id)
        gate.wait(5)

    monkeypatch.setattr(sync, "sync_user", fake_sync)
    assert sync.start_sync(1)
    assert not sync.start_sync(1)  # second key saved while the first sync runs
    gate.set()
    for _ in range(100):
        if not sync.is_syncing(1):
            break
        threading.Event().wait(0.05)
    assert calls == [1, 1]
    assert not sync.is_syncing(1)


def test_transfers_without_any_id_are_skipped_not_collapsed():
    from app.exchanges import normalize_transfer

    assert normalize_transfer("okx", "deposit", {"currency": "USDT", "amount": 10}) is None
    later = normalize_transfer("okx", "deposit", {"id": "d9", "currency": "USDT", "amount": 10})
    assert later["id"] == "okx:deposit:d9"  # stored once it has an id, no duplicate left behind
