/** Small shared presentational pieces. */
import type { ReactNode } from "react";
import { fmtPct, fmtUsd, type Kind } from "./summary";
import type { Transaction } from "./types";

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
