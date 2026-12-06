"""The cost ledger: average cost walked in time order, realized P&L per sell."""

from app import exchanges
from app.dashboard import Rates, cost_ledger

DAY = exchanges.DAY_MS
NOW = 1_800_000_000_000


def tx(kind, amount, day, cost_usd=None, exchange="binance", coin="SOL", **over):
    return {
        "exchange": exchange,
        "type": kind,
        "coin": coin,
        "amount": amount,
        "cost_usd": cost_usd,
        "quote": "USDT" if kind in ("buy", "sell") else None,
        "fee": None,
        "fee_coin": None,
        "status": "ok",
        "timestamp": NOW - (100 - day) * DAY,
        "counterpart": None,
        **over,
    }


def ledger(txs, history=None, prices=None):
    return cost_ledger(txs, Rates(history or {}, prices or {}, NOW))


def test_a_later_buy_does_not_change_the_cost_of_an_earlier_sell():
    # Buy 1 @ 20, sell 1 @ 60, then buy 0.5 @ 90: realized +40, holding costs 90.
    avg, realized = ledger([
        tx("buy", 1, 1, 20), tx("sell", 1, 2, 60), tx("buy", 0.5, 3, 45),
    ])  # fmt: skip
    assert realized[("binance", "SOL")] == [40, 1]
    assert avg["SOL"] == 90


def test_order_comes_from_timestamps_not_list_order():
    avg, realized = ledger([tx("buy", 0.5, 3, 45), tx("sell", 1, 2, 60), tx("buy", 1, 1, 20)])
    assert realized[("binance", "SOL")] == [40, 1]
    assert avg["SOL"] == 90


def test_partial_sell_uses_the_running_average():
    avg, realized = ledger([
        tx("buy", 1, 1, 100), tx("buy", 1, 2, 200), tx("sell", 1, 3, 300), tx("buy", 1, 4, 450),
    ])  # fmt: skip
    assert realized[("binance", "SOL")] == [150, 1]  # 300 - avg 150
    assert avg["SOL"] == 300  # (150 left + 450) / 2


def test_sells_book_on_their_own_exchange_against_one_cost_across_exchanges():
    avg, realized = ledger([
        tx("buy", 2, 1, 200, exchange="okx"),
        tx("withdrawal", 2, 2, exchange="okx", counterpart="binance"),
        tx("deposit", 2, 2, exchange="binance", counterpart="okx"),  # a move: no new cost
        tx("sell", 1, 3, 150, exchange="binance"),
    ])  # fmt: skip
    assert realized == {("binance", "SOL"): [50, 1]}
    assert avg["SOL"] == 100


def test_an_outside_deposit_enters_at_the_price_of_its_day():
    day = exchanges.day_start(NOW - 99 * DAY)
    avg, realized = ledger(
        [tx("buy", 1, 0, 100), tx("deposit", 1, 1), tx("sell", 2, 2, 600)],
        history={("SOL", day): 200.0},
    )
    assert realized[("binance", "SOL")] == [300, 2]  # 600 - (100 + 200)
    assert avg["SOL"] is None  # nothing left


def test_coins_of_unknown_cost_book_no_pnl():
    # Deposit with no price for its day: only the bought coin has a cost.
    avg, realized = ledger([tx("buy", 1, 0, 100), tx("deposit", 3, 1), tx("sell", 4, 2, 800)])
    assert realized[("binance", "SOL")] == [100, 1]  # 200 per coin x 1 known - 100


def test_a_withdrawal_to_outside_removes_coins_at_average_cost():
    avg, realized = ledger([
        tx("buy", 2, 1, 200), tx("withdrawal", 1, 2), tx("sell", 1, 3, 150), tx("buy", 1, 4, 300),
    ])  # fmt: skip
    assert realized[("binance", "SOL")] == [50, 1]
    assert avg["SOL"] == 300


def test_fees_lower_proceeds_and_raise_cost():
    day = exchanges.day_start(NOW - 98 * DAY)
    avg, realized = ledger(
        [
            tx("buy", 1, 1, 100, fee=0.01, fee_coin="SOL"),  # paid in the coin: 0.99 received
            tx("sell", 0.99, 2, 198, fee=0.5, fee_coin="BNB"),  # 0.5 BNB x 4 = 2 USD
        ],
        history={("BNB", day): 4.0},
    )
    usd, qty = realized[("binance", "SOL")]
    assert round(usd, 9) == 96 and qty == 0.99  # (198 - 2) - 100


def test_pending_and_unpriced_trades_are_left_out():
    avg, realized = ledger([
        tx("buy", 1, 1, 100), tx("buy", 5, 2, 9999, status="pending"), tx("buy", 1, 3, None),
    ])  # fmt: skip
    assert avg["SOL"] == 100 and not realized


def test_rates_use_the_day_then_recent_current_price():
    day = exchanges.day_start(NOW - 10 * DAY)
    rates = Rates({("BTC", day): 30_000.0}, {"BTC": 90_000.0}, NOW)
    assert rates.at("BTC", day + 5) == 30_000
    assert rates.at("BTC", NOW - DAY) == 90_000  # today's candle isn't stored yet
    assert rates.at("BTC", NOW - 20 * DAY) is None
    assert rates.at("USDC", 0) == 1
