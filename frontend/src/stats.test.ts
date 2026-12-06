import { describe, expect, it } from "vitest";
import { activityStats, coinTrades, exchangeSplit, monthlyFlows, movers, sortHoldings } from "./stats";
import { portfolio } from "./summary";
import type { SummaryRow, Transaction } from "./types";

const DAY = 86_400_000;
const NOW = Date.UTC(2026, 10, 15); // 15 Nov 2026

const tx = (over: Partial<Transaction>): Transaction => ({
  id: Math.random().toString(), exchange: "okx", type: "buy", coin: "BTC", amount: 1, price: null, quote: "USDT",
  cost: null, cost_usd: null, fee: null, fee_coin: null, status: "ok", network: null, txid: null, timestamp: NOW, counterpart: null, ...over,
});

const row = (exchange: string, coin: string, over: Partial<SummaryRow> = {}): SummaryRow => ({
  exchange, coin, balance: 0, earn: 0, deposited: 0, withdrawn: 0, bought: 0, sold: 0,
  buy_usd: 0, buy_usd_qty: 0, sell_usd: 0, sell_usd_qty: 0, trades: 0, moved_in: 0, moved_out: 0,
  realized_usd: 0, realized_qty: 0, avg_cost: null, ...over,
});

describe("monthlyFlows", () => {
  const txs = [
    tx({ type: "buy", cost_usd: 100 }),
    tx({ type: "sell", cost_usd: 40, timestamp: Date.UTC(2026, 9, 3) }),
    tx({ type: "deposit" }),
    tx({ type: "deposit", status: "pending" }), // not counted
    tx({ type: "buy", cost_usd: 999, timestamp: Date.UTC(2020, 0, 1) }), // outside the range
  ];
  const flows = monthlyFlows(txs, 3, NOW);

  it("covers every month, empty ones included, oldest first", () => {
    expect(flows.map((f) => f.month)).toEqual(["2026-09", "2026-10", "2026-11"]);
    expect(flows[0]).toMatchObject({ bought: 0, sold: 0, deposits: 0 });
  });

  it("sums USD per month and counts settled transfers", () => {
    expect(flows[2]).toMatchObject({ bought: 100, deposits: 1 });
    expect(flows[1].sold).toBe(40);
  });

  it("works across a year boundary", () => {
    expect(monthlyFlows([], 2, Date.UTC(2026, 0, 10)).map((f) => f.month)).toEqual(["2025-12", "2026-01"]);
  });
});

it("splits value by exchange", () => {
  const rows = [row("okx", "BTC", { balance: 1 }), row("bybit", "BTC", { balance: 2 }), row("okx", "XYZ", { balance: 9 })];
  expect(exchangeSplit(rows, { BTC: 10 })).toEqual([{ exchange: "bybit", value: 20 }, { exchange: "okx", value: 10 }]);
});

it("ranks gainers and losers apart", () => {
  const rows = [
    row("all", "UP", { balance: 1, avg_cost: 10 }), // +100%
    row("all", "DOWN", { balance: 1, avg_cost: 40 }), // -50%
    row("all", "DUST", { balance: 0.001, avg_cost: 1 }), // worth < $1: skipped
  ];
  const { holdings } = portfolio(rows, { UP: 20, DOWN: 20, DUST: 20 }, []);
  const m = movers(holdings);
  expect(m.best.map((h) => h.coin)).toEqual(["UP"]);
  expect(m.worst.map((h) => h.coin)).toEqual(["DOWN"]);
});

it("summarizes activity", () => {
  const s = activityStats([
    tx({ type: "buy", cost_usd: 10, timestamp: NOW - DAY }),
    tx({ type: "buy", coin: "ETH", cost_usd: 5 }),
    tx({ type: "sell", cost_usd: 7 }),
    tx({ type: "withdrawal" }),
  ]);
  expect(s).toMatchObject({ trades: 3, buys: 2, sells: 1, withdrawals: 1, boughtUsd: 15, soldUsd: 7, first: NOW - DAY });
  expect(s.mostTraded).toEqual({ coin: "BTC", trades: 2 });
});

it("counts a move between exchanges once, not as a deposit and a withdrawal", () => {
  const txs = [
    tx({ type: "withdrawal", exchange: "binance", counterpart: "okx" }),
    tx({ type: "deposit", exchange: "okx", counterpart: "binance" }),
    tx({ type: "deposit" }),
  ];
  expect(activityStats(txs)).toMatchObject({ deposits: 1, withdrawals: 0, moves: 1 });
  const month = monthlyFlows(txs, 1, NOW)[0];
  expect([month.deposits, month.withdrawals]).toEqual([1, 0]);
});

it("turns a coin's trades into USD price points, oldest first", () => {
  const pts = coinTrades([
    tx({ amount: 2, cost_usd: 100, timestamp: NOW }),
    tx({ type: "sell", amount: 1, cost_usd: 80, timestamp: NOW - DAY }),
    tx({ coin: "ETH", amount: 1, cost_usd: 1 }),
    tx({ amount: 1, cost_usd: null }), // unknown USD value: no point
  ], "BTC");
  expect(pts.map((p) => [p.side, p.price])).toEqual([["sell", 80], ["buy", 50]]);
});

it("sorts holdings with missing values last in both directions", () => {
  const { holdings } = portfolio(
    [row("all", "A", { balance: 1 }), row("all", "B", { balance: 3 }), row("all", "C", { balance: 2 })],
    { A: 1, B: 1 }, [],
  );
  expect(sortHoldings(holdings, "value", "desc").map((h) => h.coin)).toEqual(["B", "A", "C"]);
  expect(sortHoldings(holdings, "value", "asc").map((h) => h.coin)).toEqual(["A", "B", "C"]);
  expect(sortHoldings(holdings, "coin", "asc").map((h) => h.coin)).toEqual(["A", "B", "C"]);
});
