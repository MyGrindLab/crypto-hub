import type { OpenOrder } from "./types";

/** Open orders are cached server-side for 15 s; the UI reuses its copy for as long. */
export const ORDERS_MAX_AGE = 15_000;

/** True when data fetched at `fetchedAt` (client clock, ms) is still fresh at `now`. */
export const isFresh = (fetchedAt: number | null, now: number, maxAge = ORDERS_MAX_AGE): boolean =>
  fetchedAt !== null && now - fetchedAt < maxAge;

/** Orders on one exchange ("all" = every exchange) and of one coin ("all" = every coin). Keeps order. */
export function filterOrders(orders: OpenOrder[], exchange: string, coin = "all"): OpenOrder[] {
  return orders.filter((o) => (exchange === "all" || o.exchange === exchange) && (coin === "all" || o.coin === coin));
}

/** Filled share of the order (0..1); null when the amount is 0 or unknown. */
export function filledPct(o: Pick<OpenOrder, "amount" | "filled">): number | null {
  return o.amount > 0 ? o.filled / o.amount : null;
}

/** Distinct coins, sorted, for a coin filter. */
export const orderCoins = (orders: OpenOrder[]): string[] => [...new Set(orders.map((o) => o.coin))].sort();
