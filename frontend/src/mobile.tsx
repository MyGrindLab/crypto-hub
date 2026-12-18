/** Phone-only pieces (≤640px): icons, coin avatars, and card rows used in place of the wide tables. */
import { type CSSProperties, useEffect, useState, useSyncExternalStore } from "react";
import { type Holding, dayLabel, fmtAgo, fmtAmount, fmtDate, fmtPct, fmtUsd, groupByDay } from "./summary";
import type { Transaction } from "./types";
import { Pnl, TxBadge } from "./ui";

const phone = window.matchMedia("(max-width: 640px)"); // same breakpoint as styles.css
const subscribe = (cb: () => void) => {
  phone.addEventListener("change", cb);
  return () => phone.removeEventListener("change", cb);
};
/** True on phones: lets a view render only the layout it shows, not both. */
export const usePhone = () => useSyncExternalStore(subscribe, () => phone.matches);

const PATHS = {
  overview: "M4 11.5 12 4l8 7.5V20h-5.5v-5.5h-5V20H4z",
  holdings: "M4 7.5h14a2 2 0 0 1 2 2V18a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zm0 0A2.5 2.5 0 0 1 6.5 5H16v2.5M16 13.75h.01",
  activity: "M8 4v15m0 0-4-4m4 4 4-4M16 20V5m0 0-4 4m4-4 4 4",
  statistics: "M5 20v-7m7 7V4m7 16v-10",
  settings: "M4 7h9m5 0h2M4 17h2m5 0h9M15.5 4.5v5M8.5 14.5v5",
  sync: "M20 11a8 8 0 0 0-14.5-3.5L4 9.5M4 4.5v5h5M4 13a8 8 0 0 0 14.5 3.5l1.5-2M20 19.5v-5h-5",
  filter: "M4 6h16M7 12h10M10 18h4",
};
export function Icon({ name }: { name: keyof typeof PATHS }) {
  return (
    <svg className="icon" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">
      <path d={PATHS[name]} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** Letter avatar with a stable hue per coin: no logo downloads. */
export function CoinIcon({ coin }: { coin: string }) {
  let hue = 0;
  for (const c of coin) hue = (hue * 31 + c.charCodeAt(0)) % 360;
  return <span className="coin-icon" style={{ "--hue": hue } as CSSProperties} aria-hidden="true">{coin.slice(0, 3)}</span>;
}

/** "12 min ago", kept current while the page stays open. */
export function Ago({ ms }: { ms: number }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => tick((n) => n + 1), 60_000);
    return () => clearInterval(id);
  }, []);
  return fmtAgo(ms);
}

export function HoldingList({ rows, onCoin }: { rows: Holding[]; onCoin: (coin: string) => void }) {
  if (rows.length === 0) return <p className="card muted">No holdings</p>;
  return (
    <ul className="m-list">
      {rows.map((h) => (
        <li key={h.coin}>
          <button className="m-row" onClick={() => onCoin(h.coin)}>
            <CoinIcon coin={h.coin} />
            <span className="m-main">
              <span><strong>{h.coin}</strong> <span className="muted">{fmtAmount(h.balance)}</span></span>
              {!h.isCash && <span className="muted">avg {fmtUsd(h.avgBuy)}</span>}
              {!h.isCash && <span className="muted">now {fmtUsd(h.price)}</span>}
            </span>
            <span className="m-end">
              <strong>{fmtUsd(h.value)}</strong>
              {!h.isCash && <Pnl value={h.unrealized} />}
              {!h.isCash && h.unrealizedPct !== null && <Pnl value={h.unrealizedPct} text={fmtPct(h.unrealizedPct, true)} />}
            </span>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Operations grouped under day headings; `showCoin` is off where every row is the same coin. */
export function TxList({ txs, showCoin = true }: { txs: Transaction[]; showCoin?: boolean }) {
  if (txs.length === 0) return <p className="card muted">No operations</p>;
  return groupByDay(txs).map((g) => (
    <section key={g.day} className="m-day">
      <h3>{dayLabel(g.day)}</h3>
      <ul className="m-list">
        {g.txs.map((t) => (
          <li key={t.id} className="m-row">
            {showCoin && <CoinIcon coin={t.coin} />}
            <span className="m-main">
              <span>{showCoin && <strong>{t.coin} </strong>}<TxBadge t={t} /></span>
              <span className="muted">
                {t.timestamp ? `${fmtDate(t.timestamp).slice(11)} · ` : ""}<span className="upper">{t.exchange}</span>
                {t.status && t.status !== "ok" && ` · ${t.status}`}
              </span>
            </span>
            <span className="m-end">
              <strong>{fmtAmount(t.amount)}</strong>
              <span className="muted">
                {t.cost_usd !== null && fmtUsd(t.cost_usd)}
                {t.price !== null && ` @ ${fmtAmount(t.price)}${t.quote && t.quote !== "USDT" ? ` ${t.quote}` : ""}`}
              </span>
            </span>
          </li>
        ))}
      </ul>
    </section>
  ));
}
