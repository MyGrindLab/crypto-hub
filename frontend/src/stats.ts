/** Statistics derived from the dashboard payload: pure functions, tested in stats.test.ts. */
import { type Holding, kind } from "./summary";
import type { SummaryRow, Transaction } from "./types";

const counted = (t: Transaction) => t.status === "ok" || t.status === null;

export interface MonthFlow {
  month: string; // YYYY-MM
  bought: number; // USD
  sold: number; // USD
  deposits: number; // count, from outside (moves between the user's exchanges excluded)
  withdrawals: number; // count, to outside
}

/** Per calendar month (UTC), the last `months` months up to `now`, empty months included. */
export function monthlyFlows(txs: Transaction[], months: number, now = Date.now()): MonthFlow[] {
  const end = new Date(now);
  const keys: string[] = [];
  for (let i = months - 1; i >= 0; i--) {
    const d = new Date(Date.UTC(end.getUTCFullYear(), end.getUTCMonth() - i, 1));
    keys.push(d.toISOString().slice(0, 7));
  }
  const byMonth = new Map(keys.map((k) => [k, { month: k, bought: 0, sold: 0, deposits: 0, withdrawals: 0 }]));
  for (const t of txs) {
    if (!t.timestamp || !counted(t)) continue;
    const m = byMonth.get(new Date(t.timestamp).toISOString().slice(0, 7));
    if (!m) continue;
    if (t.type === "buy") m.bought += t.cost_usd ?? 0;
    else if (t.type === "sell") m.sold += t.cost_usd ?? 0;
    else if (kind(t) === "deposit") m.deposits += 1;
    else if (kind(t) === "withdrawal") m.withdrawals += 1;
  }
  return [...byMonth.values()];
}

/** USD value held on each exchange, largest first. */
export function exchangeSplit(rows: SummaryRow[], prices: Record<string, number>) {
  const out = new Map<string, number>();
  for (const r of rows) out.set(r.exchange, (out.get(r.exchange) ?? 0) + r.balance * (prices[r.coin] ?? 0));
  return [...out].map(([exchange, value]) => ({ exchange, value })).sort((a, b) => b.value - a.value);
}

/** Best and worst holdings by unrealized % (only coins with an average buy price). */
export function movers(holdings: Holding[], n = 5) {
  const ranked = holdings
    .filter((h) => h.unrealizedPct !== null && (h.value ?? 0) >= 1)
    .sort((a, b) => b.unrealizedPct! - a.unrealizedPct!);
  return {
    best: ranked.filter((h) => h.unrealizedPct! > 0).slice(0, n),
    worst: ranked.filter((h) => h.unrealizedPct! < 0).reverse().slice(0, n),
  };
}

export interface ActivityStats {
  trades: number;
  buys: number;
  sells: number;
  deposits: number;
  withdrawals: number;
  moves: number; // transfers between the user's exchanges (pairs)
  boughtUsd: number;
  soldUsd: number;
  first: number | null;
  mostTraded: { coin: string; trades: number } | null;
}

export function activityStats(txs: Transaction[]): ActivityStats {
  const s: ActivityStats = {
    trades: 0, buys: 0, sells: 0, deposits: 0, withdrawals: 0, moves: 0, boughtUsd: 0, soldUsd: 0, first: null, mostTraded: null,
  };
  const perCoin = new Map<string, number>();
  for (const t of txs) {
    if (!counted(t)) continue;
    if (t.timestamp && (s.first === null || t.timestamp < s.first)) s.first = t.timestamp;
    if (kind(t) === "move") { if (t.type === "withdrawal") s.moves++; }
    else if (t.type === "deposit") s.deposits++;
    else if (t.type === "withdrawal") s.withdrawals++;
    else {
      s.trades++;
      perCoin.set(t.coin, (perCoin.get(t.coin) ?? 0) + 1);
      if (t.type === "buy") { s.buys++; s.boughtUsd += t.cost_usd ?? 0; }
      else { s.sells++; s.soldUsd += t.cost_usd ?? 0; }
    }
  }
  for (const [coin, trades] of perCoin) if (!s.mostTraded || trades > s.mostTraded.trades) s.mostTraded = { coin, trades };
  return s;
}

export interface TradePoint {
  t: number;
  price: number; // USD per coin
  amount: number;
  side: "buy" | "sell";
  exchange: string;
}

/** One coin's trades as (time, USD price) points, for the coin chart. */
export function coinTrades(txs: Transaction[], coin: string): TradePoint[] {
  return txs
    .filter((t) => t.coin === coin && (t.type === "buy" || t.type === "sell") && t.timestamp && t.cost_usd && t.amount)
    .map((t) => ({
      t: t.timestamp!, price: t.cost_usd! / t.amount, amount: t.amount, side: t.type as "buy" | "sell", exchange: t.exchange,
    }))
    .sort((a, b) => a.t - b.t);
}

export type SortKey = "coin" | "value" | "balance" | "price" | "avgBuy" | "unrealized" | "unrealizedPct" | "avgSellPct" | "trades";

/** Sort holdings by a column; missing values always go last. */
export function sortHoldings(holdings: Holding[], key: SortKey, dir: "asc" | "desc"): Holding[] {
  const sign = dir === "asc" ? 1 : -1;
  return [...holdings].sort((a, b) => {
    if (key === "coin") return sign * a.coin.localeCompare(b.coin);
    const x = a[key], y = b[key];
    if (x === null || x === undefined) return y === null || y === undefined ? 0 : 1;
    if (y === null || y === undefined) return -1;
    return sign * ((x as number) - (y as number));
  });
}
