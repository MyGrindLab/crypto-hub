/** Small shared presentational pieces. */
import type { ReactNode } from "react";
import { filledPct } from "./orders";
import { fmtAmount, fmtDate, fmtPct, fmtUsd, type Kind } from "./summary";
import type { OpenOrder, Transaction } from "./types";

export const TYPE_LABEL: Record<Kind, string> = {
  deposit: "↓ Deposit",
  withdrawal: "↑ Withdrawal",
  move: "⇄ Between exchanges",
  buy: "+ Buy",
  sell: "− Sell",
};

/** Type of one operation; a matched transfer names the exchange on the other side. */
export function TxBadge({ t }: { t: Transaction }) {
  if (!t.counterpart) return <span className={`badge ${t.type}`}>{TYPE_LABEL[t.type]}</span>;
  const other = t.counterpart.toUpperCase();
  return (
    <span className="badge move" title="Matched to a transfer on your other exchange: not money in or out">
      {t.type === "withdrawal" ? `⇄ To ${other}` : `⇄ From ${other}`}
    </span>
  );
}

/** Profit/loss text: sign + color, so it never relies on color alone. */
export function Pnl({ value, pct }: { value: number | null; pct?: number | null }) {
  if (value === null) return <span className="muted">—</span>;
  const cls = value > 0 ? "good" : value < 0 ? "bad" : "";
  return (
    <span className={cls}>
      {fmtUsd(value, true)}
      {pct !== undefined && pct !== null && <small> ({fmtPct(pct, true)})</small>}
    </span>
  );
}

export function Tile({ label, children, sub }: { label: string; children: ReactNode; sub?: ReactNode }) {
  return (
    <div className="tile">
      <div className="muted">{label}</div>
      <div className="tile-value">{children}</div>
      {sub && <div className="muted tile-sub">{sub}</div>}
    </div>
  );
}

const priceIn = (n: number | null, quote: string) => (n !== null ? `${fmtAmount(n)} ${quote}` : "—");

/** Open spot orders, newest first. `empty` is the text of the row shown when there are none. */
export function OrdersTable({ orders, loading = false, empty }: { orders: OpenOrder[]; loading?: boolean; empty: string }) {
  return (
    <table className="ops orders">
      <thead>
        <tr>
          <th>Date (UTC)</th><th>Exchange</th><th>Pair</th><th>Side</th><th>Type</th>
          <th>Price</th><th>Stop price</th><th>Amount</th><th>Filled</th>
        </tr>
      </thead>
      <tbody>
        {orders.map((o) => (
          <tr key={o.id}>
            <td>{fmtDate(o.timestamp)}</td>
            <td className="upper">{o.exchange}</td>
            <td>{o.symbol}</td>
            <td><span className={`badge ${o.side}`}>{TYPE_LABEL[o.side]}</span></td>
            <td>{o.type}{o.trigger && <span className="tag" title="Conditional order: placed when the stop price is reached">stop</span>}</td>
            <td>{priceIn(o.price, o.quote)}</td>
            <td>{priceIn(o.stop_price, o.quote)}</td>
            <td>{fmtAmount(o.amount)} {o.coin}</td>
            <td>{fmtAmount(o.filled)} <small className="muted">{fmtPct(filledPct(o))}</small></td>
          </tr>
        ))}
        {orders.length === 0 && (
          <tr><td colSpan={9} className="muted">{loading ? <><span className="spinner" /> Loading open orders…</> : empty}</td></tr>
        )}
      </tbody>
    </table>
  );
}
