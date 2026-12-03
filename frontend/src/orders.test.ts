import { describe, expect, it } from "vitest";
import { filledPct, filterOrders, isFresh, orderCoins } from "./orders";
import type { OpenOrder } from "./types";

const order = (exchange: string, coin: string, over: Partial<OpenOrder> = {}): OpenOrder => ({
  id: `${exchange}:${coin}`, exchange, symbol: `${coin}/USDT`, coin, quote: "USDT", side: "buy", type: "limit",
  trigger: false, price: 1, stop_price: null, amount: 1, filled: 0, remaining: 1, timestamp: 1, ...over,
});

describe("filterOrders", () => {
  const orders = [order("okx", "BTC"), order("bybit", "ETH"), order("okx", "ETH")];

  it("keeps everything for all/all", () => {
    expect(filterOrders(orders, "all")).toEqual(orders);
  });

  it("filters by exchange, coin, and both", () => {
    expect(filterOrders(orders, "okx").map((o) => o.id)).toEqual(["okx:BTC", "okx:ETH"]);
    expect(filterOrders(orders, "all", "ETH").map((o) => o.id)).toEqual(["bybit:ETH", "okx:ETH"]);
    expect(filterOrders(orders, "bybit", "BTC")).toEqual([]);
  });
});

describe("filledPct", () => {
  it("is the filled share", () => {
    expect(filledPct({ amount: 4, filled: 1 })).toBe(0.25);
    expect(filledPct({ amount: 4, filled: 0 })).toBe(0);
  });

  it("is null for a zero amount", () => {
    expect(filledPct({ amount: 0, filled: 0 })).toBeNull();
  });
});

describe("isFresh", () => {
  it("is false when never fetched", () => {
    expect(isFresh(null, 1000)).toBe(false);
  });

  it("expires after 15 s", () => {
    expect(isFresh(0, 14_999)).toBe(true);
    expect(isFresh(0, 15_000)).toBe(false);
  });
});

describe("orderCoins", () => {
  it("is distinct and sorted", () => {
    expect(orderCoins([order("okx", "ETH"), order("bybit", "BTC"), order("okx", "BTC")])).toEqual(["BTC", "ETH"]);
  });
});
