import { useEffect, useMemo } from "react";
import { ScatterChart, type Series } from "./charts";
import { filterOrders } from "./orders";
import { coinTrades } from "./stats";
import { type Holding, fmtAmount, fmtDate, fmtPct, fmtUsd, mergeByCoin, portfolio } from "./summary";
import type { Dashboard, OpenOrder } from "./types";
import { OrdersTable, Pnl, TxBadge } from "./ui";

const SIDES: Series[] = [{ name: "Buy", cls: "s1" }, { name: "Sell", cls: "s2" }];

/** Side panel with everything about one coin: P&L, trades chart, per-exchange split, open orders, operations.
 * `orders` is every open order (all coins, all exchanges), or null while not loaded yet. */
export default function CoinPanel({ holding: h, data, orders, onClose }: {
  holding: Holding;
  data: Dashboard;
  orders: OpenOrder[] | null;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const trades = useMemo(() => coinTrades(data.transactions, h.coin), [data, h.coin]);
  const ops = useMemo(() => data.transactions.filter((t) => t.coin === h.coin), [data, h.coin]);
  const coinOrders = useMemo(() => filterOrders(orders ?? [], "all", h.coin), [orders, h.coin]);
  const perExchange = useMemo(
    () => data.exchanges
      .map((x) => portfolio(mergeByCoin(data.summary.filter((r) => r.coin === h.coin), x.name), data.prices, data.usd_coins).holdings[0])
      .filter(Boolean),
    [data, h.coin],
  );

  const refs = [];
  if (h.avgBuy !== null) refs.push({ y: h.avgBuy, label: "Avg buy", cls: "avg" });
  if (h.price !== null) refs.push({ y: h.price, label: "Now", cls: "now" });

  return (
    <div className="overlay" onClick={onClose}>
      <aside className="panel" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={`${h.coin} details`}>
        <header>
          <h2>{h.coin}</h2>
          <span className="muted">{fmtUsd(h.price)}</span>
          <button onClick={onClose} aria-label="Close">✕</button>
        </header>

        <div className="tiles small">
          <div className="tile"><div className="muted">Balance</div><div className="tile-value">{fmtAmount(h.balance)}</div>
            {h.earn > 0 && <div className="muted">{fmtAmount(h.earn)} in Earn</div>}</div>
          <div className="tile"><div className="muted">Value</div><div className="tile-value">{fmtUsd(h.value)}</div>
            <div className="muted">{fmtPct(h.share)} of portfolio</div></div>
          <div className="tile"><div className="muted">Avg buy</div><div className="tile-value">{fmtUsd(h.avgBuy)}</div></div>
          <div className="tile"><div className="muted">Unrealized</div><div className="tile-value"><Pnl value={h.unrealized} pct={h.unrealizedPct} /></div></div>
          <div className="tile"><div className="muted">Realized</div><div className="tile-value"><Pnl value={h.realized} /></div></div>
        </div>

        <h3>Trades vs. average and today's price</h3>
        <ScatterChart
          series={SIDES}
          points={trades.map((t) => ({ x: t.t, y: t.price, s: t.side === "buy" ? 0 : 1, label: `${t.side === "buy" ? "Bought" : "Sold"} ${fmtAmount(t.amount)} on ${t.exchange}` }))}
          refs={refs}
          fmt={fmtUsd}
          empty="No trades with a USD price for this coin."
        />

        <div className="split">
          <div>
            <h3>By exchange</h3>
            <table>
              <thead><tr><th>Exchange</th><th>Balance</th><th>Avg buy</th><th>Trades</th></tr></thead>
              <tbody>
                {perExchange.map((x) => (
                  <tr key={x.exchange}><td className="upper">{x.exchange}</td><td>{fmtAmount(x.balance)}</td><td>{fmtUsd(x.avgBuy)}</td><td>{x.trades || "—"}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
          <div>
            <h3>Totals</h3>
            <table>
              <tbody>
                <tr><td>Bought</td><td>{fmtAmount(h.bought)} <small className="muted">for {fmtUsd(h.buy_usd)}</small></td></tr>
                <tr><td>Sold</td><td>{fmtAmount(h.sold)} <small className="muted">for {fmtUsd(h.sell_usd)}</small></td></tr>
                <tr><td>Deposited</td><td>{fmtAmount(h.deposited)}</td></tr>
                <tr><td>Withdrawn</td><td>{fmtAmount(h.withdrawn)}</td></tr>
                {(h.moved_in > 0 || h.moved_out > 0) && (
                  <tr><td>Between exchanges</td><td>{fmtAmount(h.moved_in)} in · {fmtAmount(h.moved_out)} out</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {coinOrders.length > 0 && (
          <>
            <h3>Open orders <span className="muted">({coinOrders.length})</span></h3>
            <div className="scroll-x"><OrdersTable orders={coinOrders} empty="" /></div>
          </>
        )}

        <h3>Operations <span className="muted">({ops.length})</span></h3>
        <table className="ops">
          <thead><tr><th>Date (UTC)</th><th>Exchange</th><th>Type</th><th>Amount</th><th>Price</th><th>Total</th></tr></thead>
          <tbody>
            {ops.slice(0, 100).map((t) => (
              <tr key={t.id}>
                <td>{fmtDate(t.timestamp)}</td>
                <td className="upper">{t.exchange}</td>
                <td><TxBadge t={t} />{t.status !== "ok" && t.status && <small className="muted"> {t.status}</small>}</td>
                <td>{fmtAmount(t.amount)}</td>
                <td>{t.price !== null ? `${fmtAmount(t.price)} ${t.quote}` : "—"}</td>
                <td>{t.cost_usd !== null ? fmtUsd(t.cost_usd) : "—"}</td>
              </tr>
            ))}
            {ops.length === 0 && <tr><td colSpan={6} className="muted">No operations</td></tr>}
          </tbody>
        </table>
      </aside>
    </div>
  );
}
