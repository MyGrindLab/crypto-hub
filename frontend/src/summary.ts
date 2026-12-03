import type { SummaryRow, Transaction, TxType } from "./types";

const ADDITIVE = [
  "balance", "earn", "deposited", "withdrawn", "bought", "sold",
  "buy_usd", "buy_usd_qty", "sell_usd", "sell_usd_qty", "trades", "moved_in", "moved_out",
] as const;

/** What an operation is for filtering and counting: a matched transfer is a "move" between exchanges. */
export type Kind = TxType | "move";
export const kind = (t: Transaction): Kind => (t.counterpart ? "move" : t.type);

/** Merge per-exchange rows into one row per coin ("all" = every exchange). */
export function mergeByCoin(rows: SummaryRow[], exchange: string): SummaryRow[] {
  const picked = exchange === "all" ? rows : rows.filter((r) => r.exchange === exchange);
  const merged = new Map<string, SummaryRow>();
  for (const r of picked) {
    const m = merged.get(r.coin);
    if (!m) merged.set(r.coin, { ...r, exchange });
    else for (const k of ADDITIVE) m[k] += r[k];
  }
  return [...merged.values()];
}

export interface Holding extends SummaryRow {
  isCash: boolean;
  price: number | null;
  value: number | null;
  share: number | null; // of total portfolio value
  avgBuy: number | null;
  avgSell: number | null;
  /** (price − avg buy) × balance: profit/loss on what you still hold. */
  unrealized: number | null;
  unrealizedPct: number | null;
  /** sell proceeds − avg buy × sold amount: profit/loss already taken. */
  realized: number | null;
}

export interface Totals {
  value: number;
  invested: number;
  unrealized: number;
  realized: number;
}

/** Holdings with value and P&L (average-cost method), sorted by value. */
export function portfolio(
  rows: SummaryRow[],
  prices: Record<string, number>,
  usdCoins: string[],
): { holdings: Holding[]; totals: Totals } {
  const cash = new Set(usdCoins);
  const holdings: Holding[] = rows.map((r) => {
    const isCash = cash.has(r.coin);
    const price = prices[r.coin] ?? null;
    const value = price !== null ? r.balance * price : null;
    const avgBuy = !isCash && r.buy_usd_qty > 0 ? r.buy_usd / r.buy_usd_qty : null;
    const avgSell = !isCash && r.sell_usd_qty > 0 ? r.sell_usd / r.sell_usd_qty : null;
    const unrealized =
      avgBuy !== null && price !== null && r.balance > 0 ? (price - avgBuy) * r.balance : null;
    const realized = avgBuy !== null && avgSell !== null ? (avgSell - avgBuy) * r.sell_usd_qty : null;
    return {
      ...r, isCash, price, value, share: null, avgBuy, avgSell, unrealized, realized,
      unrealizedPct: avgBuy !== null && price !== null ? price / avgBuy - 1 : null,
    };
  });

  const sum = (f: (h: Holding) => number | null) => holdings.reduce((s, h) => s + (f(h) ?? 0), 0);
  const totals: Totals = {
    value: sum((h) => h.value),
    invested: sum((h) => (h.isCash ? 0 : h.buy_usd)),
    unrealized: sum((h) => h.unrealized),
    realized: sum((h) => h.realized),
  };
  for (const h of holdings) h.share = h.value !== null && totals.value > 0 ? h.value / totals.value : null;
  holdings.sort((a, b) => (b.value ?? -1) - (a.value ?? -1) || b.trades - a.trades);
  return { holdings, totals };
}

/** Dust = worth under $1 with no trading history; hidden by default. */
export const isDust = (h: Holding) => (h.value ?? 0) < 1 && h.trades === 0;

export interface Filters {
  exchange: string;
  coin: string;
  type: string;
  q?: string; // free text: network, tx id, status, coin, quote
  from?: string; // YYYY-MM-DD, UTC, inclusive
  to?: string;
}

export function filterTransactions(txs: Transaction[], f: Filters): Transaction[] {
  const q = f.q?.trim().toLowerCase();
  const from = f.from ? Date.parse(`${f.from}T00:00:00Z`) : null;
  const to = f.to ? Date.parse(`${f.to}T00:00:00Z`) + 86_400_000 : null;
  return txs.filter(
    (t) =>
      (f.exchange === "all" || t.exchange === f.exchange) &&
      (f.coin === "all" || t.coin === f.coin) &&
      (f.type === "all" || kind(t) === f.type) &&
      (from === null || (t.timestamp ?? 0) >= from) &&
      (to === null || (t.timestamp ?? 0) < to) &&
      (!q || [t.network, t.txid, t.status, t.coin, t.quote].some((v) => v?.toLowerCase().includes(q))),
  );
}

/** Coin amounts: more decimals for small values, thousands separators. */
export function fmtAmount(n: number | null): string {
  if (n === null || n === undefined) return "—";
  if (n === 0) return "0";
  const digits = Math.abs(n) >= 1000 ? 2 : Math.abs(n) >= 1 ? 4 : 8;
  return n.toLocaleString("en-US", { maximumFractionDigits: digits });
}

export function fmtUsd(n: number | null, signed = false): string {
  if (n === null || n === undefined) return "—";
  const digits = Math.abs(n) >= 1 || n === 0 ? 2 : 6;
  const s = Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: Math.min(2, digits), maximumFractionDigits: digits,
  });
  const sign = n < 0 ? "−" : signed && n > 0 ? "+" : "";
  return `${sign}$${s}`;
}

export function fmtPct(n: number | null, signed = false): string {
  if (n === null || n === undefined || !isFinite(n)) return "—";
  const sign = n < 0 ? "−" : signed && n > 0 ? "+" : "";
  return `${sign}${Math.abs(n * 100).toFixed(1)}%`;
}

export function fmtDate(ms: number | null): string {
  if (!ms) return "—";
  return new Date(ms).toISOString().slice(0, 16).replace("T", " ");
}

/** A moment in the viewer's own time zone, with the zone shown, e.g. "Dec 3, 2026, 14:05 GMT+1". */
export function fmtLocalTime(ms: number | null, timeZone?: string): string {
  if (!ms) return "—";
  return new Date(ms).toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    timeZoneName: "short", timeZone,
  });
}
