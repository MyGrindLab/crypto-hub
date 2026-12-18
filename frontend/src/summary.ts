import type { SummaryRow, Transaction, TxType } from "./types";

const ADDITIVE = [
  "balance", "earn", "deposited", "withdrawn", "bought", "sold",
  "buy_usd", "buy_usd_qty", "sell_usd", "sell_usd_qty", "trades", "moved_in", "moved_out",
  "realized_usd", "realized_qty",
] as const; // avg_cost is per coin (the same on every exchange's row), so it is kept as is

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
  /** Average cost of what is held now (buys and outside deposits, in time order; from the backend). */
  avgBuy: number | null;
  /** (price − avg cost) × balance: profit/loss on what you still hold. */
  unrealized: number | null;
  unrealizedPct: number | null;
}

export interface Totals {
  value: number;
  invested: number;
  /** What the coins held now cost (avg cost × balance, where known): the base of unrealized %. */
  cost: number;
  unrealized: number;
}

/** Holdings with value and unrealized P&L (average cost from the backend's time-ordered ledger), sorted
 * by value. Nothing about sales is shown: what is sold is not reliably in the exchanges' history. */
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
    const avgBuy = !isCash ? r.avg_cost : null;
    const unrealized =
      avgBuy !== null && price !== null && r.balance > 0 ? (price - avgBuy) * r.balance : null;
    return {
      ...r, isCash, price, value, share: null, avgBuy, unrealized,
      unrealizedPct: avgBuy !== null && price !== null ? price / avgBuy - 1 : null,
    };
  });

  const sum = (f: (h: Holding) => number | null) => holdings.reduce((s, h) => s + (f(h) ?? 0), 0);
  const totals: Totals = {
    value: sum((h) => h.value),
    invested: sum((h) => (h.isCash ? 0 : h.buy_usd)),
    cost: sum((h) => (h.unrealized !== null ? h.avgBuy! * h.balance : 0)),
    unrealized: sum((h) => h.unrealized),
  };
  for (const h of holdings) h.share = h.value !== null && totals.value > 0 ? h.value / totals.value : null;
  holdings.sort((a, b) => (b.value ?? -1) - (a.value ?? -1) || b.trades - a.trades);
  return { holdings, totals };
}

/** Dust = worth under $1 with no trading history; hidden by default. */
export const isDust = (h: Holding) => (h.value ?? 0) < 1 && h.trades === 0;

// --- time ranges --------------------------------------------------------------------

const HOUR = 3_600_000;
const DAY = 24 * HOUR;

/** Quick ranges, counted back from now. */
export const PRESETS = [
  { key: "24h", label: "24h", ms: DAY },
  { key: "7d", label: "7d", ms: 7 * DAY },
  { key: "30d", label: "30d", ms: 30 * DAY },
  { key: "90d", label: "90d", ms: 90 * DAY },
  { key: "1y", label: "1y", ms: 365 * DAY },
] as const;
export type Preset = (typeof PRESETS)[number]["key"] | "all" | "custom";

/** A time filter as the user picked it; custom bounds are `datetime-local` values in the viewer's time zone. */
export interface Range {
  preset: Preset;
  from: string; // "YYYY-MM-DDTHH:mm" (or "YYYY-MM-DD"), "" = open
  to: string;
}
export const ALL_TIME: Range = { preset: "all", from: "", to: "" };

/** [from, to) in epoch ms; null = open on that side. */
export interface Bounds {
  from: number | null;
  to: number | null;
}
const ALL_BOUNDS: Bounds = { from: null, to: null };

/** "YYYY-MM-DD[THH:mm]" read in the viewer's time zone (Date.parse would read a bare date as UTC). */
export function parseLocal(s: string): number | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(s);
  if (!m) return null;
  const [, y, mo, d, h = "0", mi = "0"] = m;
  return new Date(+y, +mo - 1, +d, +h, +mi).getTime();
}

/** Bounds for a range. A custom `to` includes its whole minute, or its whole day when it is a bare date. */
export function rangeBounds(r: Range, now = Date.now()): Bounds {
  if (r.preset === "all") return ALL_BOUNDS;
  if (r.preset !== "custom") {
    const p = PRESETS.find((x) => x.key === r.preset);
    return { from: p ? now - p.ms : null, to: null };
  }
  const from = parseLocal(r.from);
  let to = parseLocal(r.to);
  if (to !== null) {
    if (r.to.includes("T")) to += 60_000;
    else { const d = new Date(to); to = new Date(d.getFullYear(), d.getMonth(), d.getDate() + 1).getTime(); } // DST-safe next midnight
  }
  return { from, to };
}

export const inBounds = (ms: number, b: Bounds) => (b.from === null || ms >= b.from) && (b.to === null || ms < b.to);

/** Why a custom range can't match anything, or null when it is fine. */
export function rangeError(r: Range): string | null {
  if (r.preset !== "custom") return null;
  const from = parseLocal(r.from), to = parseLocal(r.to);
  return from !== null && to !== null && from > to ? "“From” is after “To”." : null;
}

/** First → last value change over a series of points, or null with fewer than two. */
export function seriesChange(points: { y: number }[]): { abs: number; pct: number | null } | null {
  if (points.length < 2) return null;
  const a = points[0].y, b = points[points.length - 1].y;
  return { abs: b - a, pct: a > 0 ? b / a - 1 : null };
}

// --- filters --------------------------------------------------------------------------

export interface Filters {
  exchange: string;
  coin: string;
  type: string;
  q?: string; // free text: network, tx id, status, coin, quote
  /** Time bounds from `rangeBounds()`; omitted = all time. */
  bounds?: Bounds;
}

export function filterTransactions(txs: Transaction[], f: Filters): Transaction[] {
  const q = f.q?.trim().toLowerCase();
  const b = f.bounds ?? ALL_BOUNDS;
  return txs.filter(
    (t) =>
      (f.exchange === "all" || t.exchange === f.exchange) &&
      (f.coin === "all" || t.coin === f.coin) &&
      (f.type === "all" || kind(t) === f.type) &&
      inBounds(t.timestamp ?? 0, b) &&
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

/** The viewer's IANA time zone, e.g. "Europe/Berlin": dates below are shown in it. */
export const LOCAL_TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;

/** Compact sortable date-time in the viewer's time zone: "2026-12-03 14:05". */
export function fmtDate(ms: number | null, timeZone?: string): string {
  if (!ms) return "—";
  return new Date(ms).toLocaleString("sv-SE", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", timeZone,
  });
}

/** A moment in the viewer's own time zone, with the zone shown, e.g. "Dec 3, 2026, 14:05 GMT+1". */
export function fmtLocalTime(ms: number | null, timeZone?: string): string {
  if (!ms) return "—";
  return new Date(ms).toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
    timeZoneName: "short", timeZone,
  });
}

/** Transactions split into runs of the same local day ("YYYY-MM-DD", "—" when undated), order kept. */
export function groupByDay(txs: Transaction[], timeZone?: string): { day: string; txs: Transaction[] }[] {
  const groups: { day: string; txs: Transaction[] }[] = [];
  for (const t of txs) {
    const day = fmtDate(t.timestamp, timeZone).slice(0, 10);
    const last = groups[groups.length - 1];
    if (last?.day === day) last.txs.push(t);
    else groups.push({ day, txs: [t] });
  }
  return groups;
}

/** "Today", "Yesterday" or e.g. "Wed, Dec 16, 2026" for a local "YYYY-MM-DD". */
export function dayLabel(day: string, now = new Date()): string {
  const ms = parseLocal(day);
  if (ms === null) return "No date";
  const back = (n: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate() - n).getTime();
  if (ms === back(0)) return "Today";
  if (ms === back(1)) return "Yesterday";
  return new Date(ms).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric", year: "numeric" });
}

/** "just now", "12 min ago", "3 h ago", "2 d ago". */
export function fmtAgo(ms: number, now = Date.now()): string {
  const min = Math.floor((now - ms) / 60_000);
  if (min < 1) return "just now";
  if (min < 60) return `${min} min ago`;
  return min < 48 * 60 ? `${Math.floor(min / 60)} h ago` : `${Math.floor(min / 1440)} d ago`;
}
