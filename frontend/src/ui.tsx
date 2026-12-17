/** Small shared presentational pieces. */
import { type ReactNode, useId } from "react";
import { type Kind, PRESETS, type Preset, type Range, fmtPct, fmtUsd, rangeError } from "./summary";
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

/** Average sell price and today's price against it. Not colored good/bad: a coin that rose since
 * you sold is a missed gain, one that fell is a good exit, and either is only context. */
export function AvgSell({ h }: { h: { avgSell: number | null; avgSellPct: number | null } }) {
  if (h.avgSell === null) return <span className="muted">—</span>;
  return (
    <span title="Today's price against your average sell price">
      {fmtUsd(h.avgSell)}
      {h.avgSellPct !== null && <small className="muted"> (now {fmtPct(h.avgSellPct, true)})</small>}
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

/**
 * Time range picker: quick presets plus a custom from/to (date and time, in the viewer's time zone).
 * Lays out inline, so it fits a `.filters` row or a card header.
 */
export function RangeFilter({ value, onChange, label = "Period" }: { value: Range; onChange: (r: Range) => void; label?: string }) {
  const pick = (preset: Preset) => onChange({ ...value, preset });
  const error = rangeError(value);
  const id = useId();
  const options: { key: Preset; label: string }[] = [...PRESETS, { key: "all", label: "All" }, { key: "custom", label: "Custom" }];
  return (
    <div className="range">
      <div className="field">
        <span id={id}>{label}</span>
        <div className="seg" role="group" aria-labelledby={id}>
          {options.map((o) => (
            <button key={o.key} type="button" aria-pressed={value.preset === o.key} onClick={() => pick(o.key)}>{o.label}</button>
          ))}
        </div>
      </div>
      {value.preset === "custom" && (
        <>
          <label>From
            <input type="datetime-local" value={value.from} max={value.to || undefined} aria-invalid={!!error}
              onChange={(e) => onChange({ ...value, from: e.target.value })} />
          </label>
          <label>To
            <input type="datetime-local" value={value.to} min={value.from || undefined} aria-invalid={!!error}
              onChange={(e) => onChange({ ...value, to: e.target.value })} />
          </label>
          {(value.from || value.to) && <button type="button" className="link" onClick={() => onChange({ ...value, from: "", to: "" })}>Clear</button>}
          {error && <span className="bad small" role="alert">{error}</span>}
        </>
      )}
    </div>
  );
}
