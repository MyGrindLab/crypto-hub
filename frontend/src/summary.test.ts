import { describe, expect, it } from "vitest";
import { filterTransactions, fmtAmount, fmtLocalTime, fmtPct, fmtUsd, isDust, mergeByCoin, portfolio } from "./summary";
import type { SummaryRow, Transaction } from "./types";

const row = (exchange: string, coin: string, over: Partial<SummaryRow> = {}): SummaryRow => ({
  exchange, coin, balance: 0, earn: 0, deposited: 0, withdrawn: 0, bought: 0, sold: 0,
  buy_usd: 0, buy_usd_qty: 0, sell_usd: 0, sell_usd_qty: 0, trades: 0, moved_in: 0, moved_out: 0, ...over,
});

const tx = (exchange: string, coin: string, type: Transaction["type"]): Transaction => ({
  id: `${exchange}${coin}${type}`, exchange, coin, type, amount: 1, price: null, quote: null,
  cost: null, cost_usd: null, fee: null, fee_coin: null, status: "ok", network: null, txid: null,
  timestamp: 1, counterpart: null,
});

describe("mergeByCoin", () => {
  const rows = [row("okx", "BTC", { balance: 1, trades: 1 }), row("bybit", "BTC", { balance: 2, earn: 2 })];

  it("sums exchanges for 'all' without mutating input", () => {
    expect(mergeByCoin(rows, "all")[0].balance).toBe(3);
    expect(mergeByCoin(rows, "all")[0].earn).toBe(2);
    expect(rows[0].balance).toBe(1);
  });

  it("keeps one exchange", () => {
    expect(mergeByCoin(rows, "bybit")[0].balance).toBe(2);
  });
});

describe("portfolio", () => {
  // Bought 2 BTC for $20k (avg $10k), sold 1 for $15k, hold 1; BTC now $30k.
  const btc = row("all", "BTC", {
    balance: 1, bought: 2, sold: 1, buy_usd: 20000, buy_usd_qty: 2, sell_usd: 15000, sell_usd_qty: 1, trades: 3,
  });
  const usdt = row("all", "USDT", { balance: 500, buy_usd: 999, buy_usd_qty: 1 });
  const { holdings, totals } = portfolio([usdt, btc], { BTC: 30000, USDT: 1 }, ["USDT"]);
  const h = holdings.find((x) => x.coin === "BTC")!;

  it("computes value, average and P&L", () => {
    expect(h.value).toBe(30000);
    expect(h.avgBuy).toBe(10000);
    expect(h.unrealized).toBe(20000);
    expect(h.unrealizedPct).toBe(2);
    expect(h.realized).toBe(5000);
  });

  it("totals and shares; stablecoins carry no P&L", () => {
    expect(totals).toEqual({ value: 30500, invested: 20000, unrealized: 20000, realized: 5000 });
    expect(holdings.map((x) => x.coin)).toEqual(["BTC", "USDT"]); // by value
    expect(h.share).toBeCloseTo(30000 / 30500);
    expect(holdings[1].avgBuy).toBeNull();
  });

  it("has no P&L without buys or price", () => {
    const [only] = portfolio([row("all", "XYZ", { balance: 5 })], {}, []).holdings;
    expect([only.value, only.avgBuy, only.unrealized, only.realized]).toEqual([null, null, null, null]);
    expect(isDust(only)).toBe(true);
    expect(isDust(h)).toBe(false);
  });
});

it("filters transactions on every dimension", () => {
  const txs = [tx("okx", "BTC", "buy"), tx("okx", "ETH", "deposit"), tx("bybit", "BTC", "sell")];
  expect(filterTransactions(txs, { exchange: "all", coin: "BTC", type: "all" })).toHaveLength(2);
  expect(filterTransactions(txs, { exchange: "okx", coin: "BTC", type: "buy" })).toHaveLength(1);
});

it("filters moves between exchanges apart from outside deposits", () => {
  const txs = [tx("okx", "USDT", "deposit"), { ...tx("bybit", "USDT", "deposit"), counterpart: "binance" }];
  const all = { exchange: "all", coin: "all" };
  expect(filterTransactions(txs, { ...all, type: "deposit" }).map((t) => t.exchange)).toEqual(["okx"]);
  expect(filterTransactions(txs, { ...all, type: "move" }).map((t) => t.exchange)).toEqual(["bybit"]);
});

it("filters transactions by date range (UTC, inclusive) and free text", () => {
  const day = Date.UTC(2026, 0, 2);
  const txs = [
    { ...tx("okx", "BTC", "deposit"), timestamp: day + 3_600_000, network: "BEP20" },
    { ...tx("okx", "ETH", "deposit"), timestamp: day - 1 },
  ];
  const all = { exchange: "all", coin: "all", type: "all" };
  expect(filterTransactions(txs, { ...all, from: "2026-01-02", to: "2026-01-02" })).toHaveLength(1);
  expect(filterTransactions(txs, { ...all, q: "bep" })[0].coin).toBe("BTC");
});

it("formats numbers", () => {
  expect(fmtAmount(0.00012345)).toBe("0.00012345");
  expect(fmtUsd(12345.678)).toBe("$12,345.68");
  expect(fmtUsd(-5, true)).toBe("−$5.00");
  expect(fmtUsd(5, true)).toBe("+$5.00");
  expect(fmtUsd(0.001234)).toBe("$0.001234");
  expect(fmtPct(0.1234, true)).toBe("+12.3%");
  expect(fmtUsd(null)).toBe("—");
});

it("shows a sync time in the viewer's time zone, with the zone named", () => {
  const t = Date.UTC(2026, 11, 3, 12, 5);
  expect(fmtLocalTime(t, "Asia/Tokyo")).toMatch(/\b(21|09):05\b.*GMT\+9/);
  expect(fmtLocalTime(t, "America/New_York")).toMatch(/\b0?7:05\b/);
  expect(fmtLocalTime(t, "UTC")).toMatch(/\b12:05\b.*UTC/);
  expect(fmtLocalTime(null)).toBe("—");
});
