import { describe, expect, it } from "vitest";
import {
  ALL_TIME, dayLabel, filterTransactions, fmtAgo, fmtAmount, fmtDate, fmtLocalTime, fmtPct, fmtUsd, groupByDay, inBounds, isDust, mergeByCoin, parseLocal, portfolio,
  rangeBounds, rangeError, seriesChange,
} from "./summary";
import type { SummaryRow, Transaction } from "./types";

const row = (exchange: string, coin: string, over: Partial<SummaryRow> = {}): SummaryRow => ({
  exchange, coin, balance: 0, earn: 0, deposited: 0, withdrawn: 0, bought: 0, sold: 0,
  buy_usd: 0, buy_usd_qty: 0, sell_usd: 0, sell_usd_qty: 0, trades: 0, moved_in: 0, moved_out: 0,
  realized_usd: 0, realized_qty: 0, avg_cost: null, ...over,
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
    avg_cost: 10000, realized_usd: 5000, realized_qty: 1,
  });
  const usdt = row("all", "USDT", { balance: 500, buy_usd: 999, buy_usd_qty: 1, avg_cost: 1, realized_usd: 3, realized_qty: 1 });
  const { holdings, totals } = portfolio([usdt, btc], { BTC: 30000, USDT: 1 }, ["USDT"]);
  const h = holdings.find((x) => x.coin === "BTC")!;

  it("computes value, average and P&L", () => {
    expect(h.value).toBe(30000);
    expect(h.avgBuy).toBe(10000);
    expect(h.unrealized).toBe(20000);
    expect(h.unrealizedPct).toBe(2);
  });

  it("totals and shares; stablecoins carry no P&L", () => {
    expect(totals).toEqual({ value: 30500, invested: 20000, cost: 10000, unrealized: 20000 });
    expect(holdings.map((x) => x.coin)).toEqual(["BTC", "USDT"]); // by value
    expect(h.share).toBeCloseTo(30000 / 30500);
    expect(holdings[1].avgBuy).toBeNull();
  });

  it("has no P&L without buys or price", () => {
    const [only] = portfolio([row("all", "XYZ", { balance: 5 })], {}, []).holdings;
    expect([only.value, only.avgBuy, only.unrealized, only.unrealizedPct]).toEqual([null, null, null, null]);
    expect(isDust(only)).toBe(true);
    expect(isDust(h)).toBe(false);
  });

  it("takes cost from the ledger, the same on every exchange's row", () => {
    const rows = [
      row("okx", "SOL", { balance: 2, avg_cost: 104, trades: 2 }),
      row("bybit", "SOL", { balance: 1, avg_cost: 104, trades: 1 }),
      // No known cost: no average and no P&L rather than $0.
      row("okx", "ETH", { balance: 1, sold: 1, sell_usd: 3000, sell_usd_qty: 1, trades: 1 }),
    ];
    const { holdings: hs } = portfolio(mergeByCoin(rows, "all"), { SOL: 100, ETH: 3600 }, []);
    const sol = hs.find((x) => x.coin === "SOL")!;
    expect([sol.avgBuy, sol.balance]).toEqual([104, 3]);
    expect(sol.unrealized).toBeCloseTo(-12);
    expect(sol.unrealizedPct).toBeCloseTo(100 / 104 - 1);
    const eth = hs.find((x) => x.coin === "ETH")!;
    expect([eth.avgBuy, eth.unrealized, eth.unrealizedPct]).toEqual([null, null, null]);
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

it("filters transactions by time bounds and free text", () => {
  const day = new Date(2026, 0, 2).getTime(); // local midnight
  const txs = [
    { ...tx("okx", "BTC", "deposit"), timestamp: day + 3_600_000, network: "BEP20" },
    { ...tx("okx", "ETH", "deposit"), timestamp: day - 1 },
  ];
  const all = { exchange: "all", coin: "all", type: "all" };
  const bounds = rangeBounds({ preset: "custom", from: "2026-01-02", to: "2026-01-02" });
  expect(filterTransactions(txs, { ...all, bounds }).map((t) => t.coin)).toEqual(["BTC"]);
  expect(filterTransactions(txs, all)).toHaveLength(2);
  expect(filterTransactions(txs, { ...all, q: "bep" })[0].coin).toBe("BTC");
});

describe("time ranges", () => {
  const now = Date.UTC(2026, 11, 3, 12);

  it("reads datetime-local values in the viewer's time zone", () => {
    expect(parseLocal("2026-01-02T10:30")).toBe(new Date(2026, 0, 2, 10, 30).getTime());
    expect(parseLocal("2026-01-02")).toBe(new Date(2026, 0, 2).getTime());
    expect(parseLocal("")).toBeNull();
  });

  it("counts presets back from now and leaves the end open", () => {
    expect(rangeBounds({ ...ALL_TIME, preset: "24h" }, now)).toEqual({ from: now - 86_400_000, to: null });
    expect(rangeBounds({ ...ALL_TIME, preset: "7d" }, now).from).toBe(now - 7 * 86_400_000);
    expect(rangeBounds(ALL_TIME, now)).toEqual({ from: null, to: null });
  });

  it("includes the whole last minute (or day) of a custom range, and allows open sides", () => {
    const b = rangeBounds({ preset: "custom", from: "2026-01-02T10:00", to: "2026-01-02T10:30" });
    const at = (h: number, m: number, s = 0) => new Date(2026, 0, 2, h, m, s).getTime();
    expect(inBounds(at(9, 59, 59), b)).toBe(false);
    expect(inBounds(at(10, 0), b)).toBe(true);
    expect(inBounds(at(10, 30, 59), b)).toBe(true);
    expect(inBounds(at(10, 31), b)).toBe(false);
    expect(rangeBounds({ preset: "custom", from: "", to: "2026-01-02" }))
      .toEqual({ from: null, to: new Date(2026, 0, 3).getTime() });
  });

  it("flags a custom range that ends before it starts", () => {
    expect(rangeError({ preset: "custom", from: "2026-01-03T00:00", to: "2026-01-02T00:00" })).toMatch(/after/);
    expect(rangeError({ preset: "custom", from: "2026-01-02T00:00", to: "2026-01-02T00:00" })).toBeNull();
    expect(rangeError({ preset: "30d", from: "2026-01-03T00:00", to: "2026-01-02T00:00" })).toBeNull();
  });

  it("measures the change over a series", () => {
    expect(seriesChange([{ y: 100 }, { y: 90 }, { y: 125 }])).toEqual({ abs: 25, pct: 0.25 });
    expect(seriesChange([{ y: 0 }, { y: 5 }])).toEqual({ abs: 5, pct: null });
    expect(seriesChange([{ y: 1 }])).toBeNull();
  });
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

it("shows table dates in the viewer's time zone", () => {
  const t = Date.UTC(2026, 11, 3, 23, 5);
  expect(fmtDate(t, "UTC")).toBe("2026-12-03 23:05");
  expect(fmtDate(t, "Asia/Tokyo")).toBe("2026-12-04 08:05");
  expect(fmtDate(null)).toBe("—");
});

it("groups operations by the viewer's day, keeping order", () => {
  const at = (id: string, timestamp: number | null) => ({ id, timestamp }) as Transaction;
  const txs = [at("a", Date.UTC(2026, 11, 3, 23, 5)), at("b", Date.UTC(2026, 11, 3, 12)), at("c", null)];
  const ids = (tz: string) => groupByDay(txs, tz).map((g) => [g.day, g.txs.map((t) => t.id).join("")]);
  expect(ids("UTC")).toEqual([["2026-12-03", "ab"], ["—", "c"]]);
  expect(ids("Asia/Tokyo")).toEqual([["2026-12-04", "a"], ["2026-12-03", "b"], ["—", "c"]]);
});

it("names recent days and spells out older ones", () => {
  const now = new Date(2026, 11, 1, 9);
  expect(dayLabel("2026-12-01", now)).toBe("Today");
  expect(dayLabel("2026-11-30", now)).toBe("Yesterday");
  expect(dayLabel("2026-11-29", now)).toBe("Sun, Nov 29, 2026");
  expect(dayLabel("—", now)).toBe("No date");
});

it("says how long ago a sync was", () => {
  const MIN = 60_000, now = 1e12;
  expect([0, 12, 60, 47 * 60, 72 * 60].map((m) => fmtAgo(now - m * MIN, now))).toEqual(["just now", "12 min ago", "1 h ago", "47 h ago", "3 d ago"]);
});
