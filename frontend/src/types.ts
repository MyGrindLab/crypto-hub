export type TxType = "deposit" | "withdrawal" | "buy" | "sell";

export interface Transaction {
  id: string;
  exchange: string;
  type: TxType;
  coin: string;
  amount: number;
  price: number | null;
  quote: string | null;
  cost: number | null;
  cost_usd: number | null;
  fee: number | null;
  fee_coin: string | null;
  status: string | null;
  network: string | null;
  txid: string | null;
  timestamp: number | null;
  /** The user's other exchange on the far side of this transfer, when matched (a move, not money in/out). */
  counterpart: string | null;
}

/** Additive totals for one (exchange, coin); merged across exchanges in the UI. */
export interface SummaryRow {
  exchange: string;
  coin: string;
  balance: number; // wallets + earn
  earn: number;
  deposited: number;
  withdrawn: number;
  bought: number;
  sold: number;
  buy_usd: number;
  buy_usd_qty: number;
  sell_usd: number;
  sell_usd_qty: number;
  trades: number;
  moved_in: number; // deposits matched to a withdrawal on another of the user's exchanges
  moved_out: number;
}

export interface ExchangeStatus {
  name: string;
  /** pending = key saved, first sync not finished yet. */
  state: "ok" | "error" | "pending" | "not_configured";
  error: string | null;
  warnings: string[];
  last_sync: number | null;
}

export interface Snapshot {
  timestamp: number;
  value: number;
}

export interface Dashboard {
  generated_at: number;
  syncing: boolean;
  exchanges: ExchangeStatus[];
  prices: Record<string, number>;
  usd_coins: string[];
  summary: SummaryRow[];
  transactions: Transaction[];
  snapshots: Snapshot[];
}

export interface KeyStatus {
  exchange: string;
  configured: boolean;
  key_hint: string | null;
  needs_passphrase: boolean;
}

/** One open spot order (GET /api/orders). Ids are "<exchange>:<orderId>". */
export interface OpenOrder {
  id: string;
  exchange: string;
  symbol: string; // "BTC/USDT"
  coin: string;
  quote: string;
  side: "buy" | "sell";
  type: string; // exchange order type: "limit", "market", "stop_loss_limit", …
  /** A conditional (stop / trigger) order. */
  trigger: boolean;
  price: number | null;
  stop_price: number | null;
  amount: number;
  filled: number;
  remaining: number | null;
  timestamp: number | null;
}

/** Live per-exchange status of the open-orders fetch (no "pending": orders are read live, not synced). */
export interface OrderExchangeStatus {
  name: string;
  state: "ok" | "error" | "not_configured";
  error: string | null;
  warnings: string[];
}

export interface OrdersResponse {
  generated_at: number;
  exchanges: OrderExchangeStatus[]; // all exchanges, fixed order
  orders: OpenOrder[]; // newest first
}
