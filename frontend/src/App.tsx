import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Unauthorized, api, session } from "./api";
import { BarChart, LineChart, type Series } from "./charts";
import CoinPanel from "./CoinPanel";
import Login from "./Login";
import { filterOrders, isFresh, orderCoins } from "./orders";
import Settings from "./Settings";
import { type SortKey, activityStats, exchangeSplit, monthlyFlows, movers, sortHoldings } from "./stats";
import {
  type Filters, type Holding, filterTransactions, fmtAmount, fmtDate, fmtPct, fmtUsd, isDust, mergeByCoin, portfolio,
  type Kind,
} from "./summary";
import type { Dashboard, OrdersResponse } from "./types";
import { OrdersTable, Pnl, TYPE_LABEL, Tile, TxBadge } from "./ui";

const TABS = ["overview", "holdings", "activity", "orders", "statistics", "settings"] as const;
type Tab = (typeof TABS)[number];
const PAGE = 50;

const tabFromHash = (): Tab => {
  const h = window.location.hash.slice(1) as Tab;
  return TABS.includes(h) ? h : "overview";
};

export default function App() {
  const [user, setUser] = useState<string | null>(null);
  const [ready, setReady] = useState(!session.token());

  useEffect(() => {
    if (!session.token()) return;
    api<{ username: string }>("/me")
      .then((u) => setUser(u.username))
      .catch(() => {})
      .finally(() => setReady(true));
  }, []);

  const logout = async () => {
    await api("/auth/logout", { method: "POST" }).catch(() => {});
    session.clear();
    setUser(null);
  };

  if (!ready) return null;
  if (!user) return <Login onLogin={setUser} />;
  return <Home username={user} onLogout={logout} onExpired={() => setUser(null)} />;
}

function Home({ username, onLogout, onExpired }: { username: string; onLogout: () => void; onExpired: () => void }) {
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [tab, setTab] = useState<Tab>(tabFromHash);
  const [exchange, setExchange] = useState("all");
  const [coin, setCoin] = useState<string | null>(null);

  const handle = useCallback((e: unknown) => {
    if (e instanceof Unauthorized) onExpired();
    else setError(e instanceof Error ? e.message : String(e));
  }, [onExpired]);

  const load = useCallback(async () => {
    try {
      const d = await api<Dashboard>("/dashboard");
      setData(d);
      setSyncing(d.syncing);
      setError(null);
    } catch (e) {
      handle(e);
    }
  }, [handle]);

  useEffect(() => void load(), [load]);

  // Open orders are read live (not synced). One copy shared by the Orders tab and the coin panel: fetched when
  // either opens and the copy is missing or older than 15 s, or on Refresh. Never polled.
  const [orders, setOrders] = useState<OrdersResponse | null>(null);
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [ordersError, setOrdersError] = useState<string | null>(null);
  const ordersFetchedAt = useRef<number | null>(null);
  const ordersInFlight = useRef(false);

  const loadOrders = useCallback(async (refresh = false) => {
    if (ordersInFlight.current || (!refresh && isFresh(ordersFetchedAt.current, Date.now()))) return;
    ordersInFlight.current = true;
    setOrdersLoading(true);
    try {
      const o = await api<OrdersResponse>(refresh ? "/orders?refresh=1" : "/orders");
      setOrders(o);
      ordersFetchedAt.current = Date.now();
      setOrdersError(null);
    } catch (e) {
      if (e instanceof Unauthorized) onExpired();
      else setOrdersError(e instanceof Error ? e.message : String(e));
    } finally {
      ordersInFlight.current = false;
      setOrdersLoading(false);
    }
  }, [onExpired]);

  useEffect(() => {
    if (tab === "orders" || coin) void loadOrders();
  }, [tab, coin, loadOrders]);
  useEffect(() => {
    const onHash = () => setTab(tabFromHash());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // While a sync runs, poll its (cheap) status, then reload the dashboard once it is done.
  useEffect(() => {
    if (!syncing) return;
    const id = setInterval(async () => {
      try {
        const s = await api<{ syncing: boolean }>("/sync");
        if (!s.syncing) { setSyncing(false); load(); }
      } catch (e) { handle(e); }
    }, 3000);
    return () => clearInterval(id);
  }, [syncing, load, handle]);

  const startSync = async () => {
    try {
      await api("/sync", { method: "POST" });
      setSyncing(true);
    } catch (e) { handle(e); }
  };

  const { holdings, totals } = useMemo(
    () => portfolio(mergeByCoin(data?.summary ?? [], exchange), data?.prices ?? {}, data?.usd_coins ?? []),
    [data, exchange],
  );
  const txs = useMemo(
    () => (data?.transactions ?? []).filter((t) => exchange === "all" || t.exchange === exchange),
    [data, exchange],
  );
  const selected = coin ? holdings.find((h) => h.coin === coin) ?? null : null;
  const connected = data?.exchanges.filter((x) => x.state !== "not_configured") ?? [];
  const go = (t: Tab) => { window.location.hash = t; setTab(t); };

  return (
    <main>
      <header>
        <h1>Crypto Hub</h1>
        <nav className="tabs">
          {TABS.map((t) => (
            <a key={t} href={`#${t}`} className={t === tab ? "active" : ""} onClick={() => setTab(t)}>{t}</a>
          ))}
        </nav>
        <div className="header-right">
          <span className="muted">{syncing ? <><span className="spinner" /> Syncing…</> : data?.exchanges.some((x) => x.last_sync) ? `Synced ${fmtDate(Math.max(...data.exchanges.map((x) => x.last_sync ?? 0)))} UTC` : ""}</span>
          <button onClick={startSync} disabled={syncing || connected.length === 0}>Sync now</button>
          <span className="user">{username}</span>
          <button className="link" onClick={onLogout}>Sign out</button>
        </div>
      </header>

      {error && <p className="banner bad">Could not load data: {error}</p>}

      {data && (
        <section className="exchanges">
          {data.exchanges.map((x) => (
            <div key={x.name} className={`chip ${x.state}`}>
              <strong>{x.name}</strong>{" "}
              {{ ok: "✓ synced", error: "✕ error", pending: "… first sync", not_configured: "— no key" }[x.state]}
              {x.error && <div className="chip-detail bad">{x.error}</div>}
              {x.warnings.length > 0 && (
                <details className="chip-detail warn">
                  <summary>⚠ {x.warnings.length} part{x.warnings.length > 1 ? "s" : ""} incomplete</summary>
                  <ul>{x.warnings.map((w) => <li key={w}>{w}</li>)}</ul>
                </details>
              )}
            </div>
          ))}
          {tab !== "settings" && connected.length > 1 && (
            <label className="exchange-filter">
              Exchange
              <select value={exchange} onChange={(e) => setExchange(e.target.value)}>
                <option value="all">All</option>
                {connected.map((x) => <option key={x.name} value={x.name}>{x.name}</option>)}
              </select>
            </label>
          )}
        </section>
      )}

      {data && connected.length === 0 && tab !== "settings" && (
        <div className="card empty">
          <h2>Add an exchange to get started</h2>
          <p className="muted">Paste a read-only API key for Binance, OKX or Bybit: your history syncs in the background.</p>
          <button className="primary" onClick={() => go("settings")}>Add API keys</button>
        </div>
      )}

      {data && connected.length > 0 && tab === "overview" && (
        <Overview data={data} holdings={holdings} totals={totals} exchange={exchange} onCoin={setCoin} />
      )}
      {data && connected.length > 0 && tab === "holdings" && <Holdings holdings={holdings} onCoin={setCoin} />}
      {data && connected.length > 0 && tab === "activity" && <Activity txs={txs} coins={holdings.map((h) => h.coin)} />}
      {data && connected.length > 0 && tab === "orders" && (
        <Orders
          data={orders} loading={ordersLoading} error={ordersError} exchange={exchange}
          onRefresh={() => void loadOrders(true)} onAddKeys={() => go("settings")}
        />
      )}
      {data && connected.length > 0 && tab === "statistics" && <Statistics txs={txs} />}
      {data && tab === "settings" && <Settings statuses={data.exchanges} onChanged={() => { setSyncing(true); load(); }} onAccountDeleted={onExpired} />}
      {!data && !error && <p className="muted">Loading…</p>}

      {selected && data && <CoinPanel holding={selected} data={data} orders={orders?.orders ?? null} onClose={() => setCoin(null)} />}
    </main>
  );
}

// --- overview ---------------------------------------------------------------------

function Overview({ data, holdings, totals, exchange, onCoin }: {
  data: Dashboard;
  holdings: Holding[];
  totals: ReturnType<typeof portfolio>["totals"];
  exchange: string;
  onCoin: (coin: string) => void;
}) {
  const top = holdings.filter((h) => (h.value ?? 0) > 0);
  const shown = top.slice(0, 8);
  const other = top.slice(8).reduce((s, h) => s + (h.value ?? 0), 0);
  const maxShare = Math.max(shown[0]?.share ?? 0, other / (totals.value || 1)) || 1; // bars scale to the largest
  const split = exchangeSplit(data.summary, data.prices);
  const { best, worst } = movers(holdings);
  const pnlPct = totals.invested > 0 ? totals.unrealized / totals.invested : null;

  return (
    <>
      <section className="tiles">
        <Tile label="Portfolio value" sub={`${top.length} coins`}>{fmtUsd(totals.value)}</Tile>
        <Tile label="Spent on buys">{fmtUsd(totals.invested)}</Tile>
        <Tile label="Unrealized P&L" sub={pnlPct !== null ? `${fmtPct(pnlPct, true)} of spent` : undefined}><Pnl value={totals.unrealized} /></Tile>
        <Tile label="Realized P&L"><Pnl value={totals.realized} /></Tile>
      </section>

      <div className="grid-2">
        <div className="card">
          <h2>Portfolio value over time {exchange !== "all" && <span className="muted">(all exchanges)</span>}</h2>
          <LineChart
            points={data.snapshots.map((s) => ({ x: s.timestamp, y: s.value }))}
            fmt={(v) => fmtUsd(v).replace(/\.\d+$/, "")}
            empty="Fills in as syncs run: one point per sync (automatic every hour)."
          />
        </div>
        <div className="card">
          <h2>Allocation</h2>
          <ul className="hbars">
            {shown.map((h) => (
              <li key={h.coin} onClick={() => onCoin(h.coin)} className="clickable" title={`${h.coin}: ${fmtUsd(h.value)}`}>
                <span className="hbar-label">{h.coin}</span>
                <span className="hbar-track"><span className="hbar" style={{ width: `${((h.share ?? 0) / maxShare) * 100}%` }} /></span>
                <span className="hbar-value">{fmtPct(h.share)}</span>
              </li>
            ))}
            {other > 0 && (
              <li>
                <span className="hbar-label muted">Other</span>
                <span className="hbar-track"><span className="hbar muted-bar" style={{ width: `${(other / totals.value / maxShare) * 100}%` }} /></span>
                <span className="hbar-value">{fmtPct(other / totals.value)}</span>
              </li>
            )}
          </ul>
        </div>
      </div>

      <div className="grid-3">
        <div className="card">
          <h2>Top gainers</h2>
          <MoverList items={best} onCoin={onCoin} empty="No coin above its average buy." />
        </div>
        <div className="card">
          <h2>Top losers</h2>
          <MoverList items={worst} onCoin={onCoin} empty="No coin below its average buy." />
        </div>
        <div className="card">
          <h2>By exchange</h2>
          <ul className="hbars">
            {split.map((x) => (
              <li key={x.exchange}>
                <span className="hbar-label upper">{x.exchange}</span>
                <span className="hbar-track"><span className="hbar" style={{ width: `${(x.value / (split[0]?.value || 1)) * 100}%` }} /></span>
                <span className="hbar-value">{fmtUsd(x.value).replace(/\.\d+$/, "")}</span>
              </li>
            ))}
          </ul>
        </div>
      </div>
    </>
  );
}

function MoverList({ items, onCoin, empty }: { items: Holding[]; onCoin: (c: string) => void; empty: string }) {
  if (items.length === 0) return <p className="muted">{empty}</p>;
  return (
    <table className="compact">
      <tbody>
        {items.map((h) => (
          <tr key={h.coin} className="clickable" onClick={() => onCoin(h.coin)}>
            <td>
              <strong>{h.coin}</strong>
              <div className="muted small">{fmtUsd(h.avgBuy)} → {fmtUsd(h.price)}</div>
            </td>
            <td><Pnl value={h.unrealized} pct={h.unrealizedPct} /></td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

// --- holdings -----------------------------------------------------------------------

const COLUMNS: { key: SortKey | null; label: string; title?: string }[] = [
  { key: "coin", label: "Coin" },
  { key: "balance", label: "Balance" },
  { key: null, label: "In Earn", title: "Part of the balance held in Earn / staking" },
  { key: "price", label: "Price" },
  { key: "value", label: "Value" },
  { key: null, label: "Share" },
  { key: "avgBuy", label: "Avg buy", title: "Average price paid across your buys (USD)" },
  { key: "unrealizedPct", label: "Unrealized P&L", title: "(price − avg buy) × balance" },
  { key: "realized", label: "Realized P&L", title: "(avg sell − avg buy) × amount sold" },
  { key: null, label: "Bought / Sold" },
  { key: "trades", label: "Trades" },
];

function Holdings({ holdings, onCoin }: { holdings: Holding[]; onCoin: (coin: string) => void }) {
  const [sort, setSort] = useState<{ key: SortKey; dir: "asc" | "desc" }>({ key: "value", dir: "desc" });
  const [q, setQ] = useState("");
  const [showDust, setShowDust] = useState(false);

  const rows = sortHoldings(
    holdings.filter((h) => (showDust || !isDust(h)) && h.coin.toLowerCase().includes(q.trim().toLowerCase())),
    sort.key, sort.dir,
  );
  const toggle = (key: SortKey) =>
    setSort((s) => ({ key, dir: s.key === key && s.dir === "desc" ? "asc" : key === "coin" && s.key !== key ? "asc" : "desc" }));

  return (
    <>
      <section className="filters">
        <label>Search<input placeholder="Coin…" value={q} onChange={(e) => setQ(e.target.value)} /></label>
        <label className="check">
          <input type="checkbox" checked={showDust} onChange={(e) => setShowDust(e.target.checked)} />
          Show dust (&lt; $1, never traded)
        </label>
      </section>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              {COLUMNS.map((c) => (
                <th key={c.label} title={c.title} className={c.key ? "sortable" : ""} onClick={() => c.key && toggle(c.key)}
                  aria-sort={sort.key === c.key ? (sort.dir === "asc" ? "ascending" : "descending") : undefined}>
                  {c.label}{sort.key === c.key && (sort.dir === "asc" ? " ▲" : " ▼")}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((h) => (
              <tr key={h.coin} className="clickable" onClick={() => onCoin(h.coin)} title="Details">
                <td><strong>{h.coin}</strong></td>
                <td>{fmtAmount(h.balance)}</td>
                <td>{h.earn ? fmtAmount(h.earn) : <span className="muted">—</span>}</td>
                <td>{fmtUsd(h.price)}</td>
                <td>{fmtUsd(h.value)}</td>
                <td className="share">
                  <span className="bar" style={{ width: `${(h.share ?? 0) * 100}%` }} />
                  {fmtPct(h.share)}
                </td>
                <td>{h.isCash ? "" : fmtUsd(h.avgBuy)}</td>
                <td>{h.isCash ? "" : <Pnl value={h.unrealized} pct={h.unrealizedPct} />}</td>
                <td>{h.isCash ? "" : <Pnl value={h.realized} />}</td>
                <td>{h.trades ? `${fmtAmount(h.bought)} / ${fmtAmount(h.sold)}` : "—"}</td>
                <td>{h.trades || "—"}</td>
              </tr>
            ))}
            {rows.length === 0 && <tr><td colSpan={COLUMNS.length} className="muted">No holdings</td></tr>}
          </tbody>
        </table>
      </div>
      <p className="note muted">
        Click a coin for its trades chart and history. P&amp;L uses your average buy price; trades quoted in BTC/ETH/EUR
        are converted at today's price. Balances include Earn (flexible, locked, on-chain).
      </p>
    </>
  );
}

// --- activity -----------------------------------------------------------------------

function Activity({ txs, coins }: { txs: Dashboard["transactions"]; coins: string[] }) {
  const [f, setF] = useState<Filters>({ exchange: "all", coin: "all", type: "all", q: "", from: "", to: "" });
  const [page, setPage] = useState(0);
  const rows = useMemo(() => filterTransactions(txs, f), [txs, f]);
  const pages = Math.max(1, Math.ceil(rows.length / PAGE));
  const set = (patch: Partial<Filters>) => { setF((x) => ({ ...x, ...patch })); setPage(0); };

  return (
    <>
      <section className="filters">
        <label>Coin
          <select value={f.coin} onChange={(e) => set({ coin: e.target.value })}>
            <option value="all">All</option>
            {[...new Set([...coins, ...txs.map((t) => t.coin)])].sort().map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        <label>Type
          <select value={f.type} onChange={(e) => set({ type: e.target.value })}>
            <option value="all">All</option>
            {(Object.keys(TYPE_LABEL) as Kind[]).map((t) => <option key={t} value={t}>{TYPE_LABEL[t]}</option>)}
          </select>
        </label>
        <label>From<input type="date" value={f.from} onChange={(e) => set({ from: e.target.value })} /></label>
        <label>To<input type="date" value={f.to} onChange={(e) => set({ to: e.target.value })} /></label>
        <label>Search<input placeholder="Network, tx id, status…" value={f.q} onChange={(e) => set({ q: e.target.value })} /></label>
        <span className="muted count">{rows.length} operations</span>
      </section>
      <div className="table-wrap">
        <table className="ops">
          <thead>
            <tr>
              <th>Date (UTC)</th><th>Exchange</th><th>Type</th><th>Coin</th><th>Amount</th>
              <th>Price</th><th>Total</th><th>Total USD</th><th>Fee</th><th>Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.slice(page * PAGE, (page + 1) * PAGE).map((t) => (
              <tr key={t.id}>
                <td>{fmtDate(t.timestamp)}</td>
                <td className="upper">{t.exchange}</td>
                <td><TxBadge t={t} /></td>
                <td>{t.coin}</td>
                <td>{fmtAmount(t.amount)}</td>
                <td>{t.price !== null ? `${fmtAmount(t.price)} ${t.quote}` : "—"}</td>
                <td>{t.cost !== null ? `${fmtAmount(t.cost)} ${t.quote}` : "—"}</td>
                <td>{t.cost_usd !== null ? fmtUsd(t.cost_usd) : "—"}</td>
                <td>{t.fee ? `${fmtAmount(t.fee)} ${t.fee_coin ?? ""}` : "—"}</td>
                <td title={t.txid ?? ""}>{t.status ?? "—"}{t.network ? ` · ${t.network}` : ""}</td>
              </tr>
            ))}
            {rows.length === 0 && <tr><td colSpan={10} className="muted">No operations</td></tr>}
          </tbody>
        </table>
      </div>
      {pages > 1 && (
        <div className="pager">
          <button disabled={page === 0} onClick={() => setPage(page - 1)}>← Newer</button>
          <span className="muted">Page {page + 1} of {pages}</span>
          <button disabled={page >= pages - 1} onClick={() => setPage(page + 1)}>Older →</button>
        </div>
      )}
    </>
  );
}

// --- open orders --------------------------------------------------------------------

function Orders({ data, loading, error, exchange, onRefresh, onAddKeys }: {
  data: OrdersResponse | null;
  loading: boolean;
  error: string | null;
  exchange: string;
  onRefresh: () => void;
  onAddKeys: () => void;
}) {
  const [coin, setCoin] = useState("all");
  const onExchange = useMemo(() => filterOrders(data?.orders ?? [], exchange), [data, exchange]);
  const rows = useMemo(() => filterOrders(onExchange, "all", coin), [onExchange, coin]);
  const coins = orderCoins(onExchange);
  if (coin !== "all" && !coins.includes(coin)) coins.push(coin); // keep the current choice selectable

  const statuses = (data?.exchanges ?? []).filter((x) => exchange === "all" || x.name === exchange);
  const failed = statuses.filter((x) => x.state === "error");
  const warnings = statuses.flatMap((x) => x.warnings.map((w) => `${x.name}: ${w}`));
  const noneConfigured = data !== null && data.exchanges.every((x) => x.state === "not_configured");

  return (
    <>
      <section className="filters orders-bar">
        <label>Coin
          <select value={coin} onChange={(e) => setCoin(e.target.value)}>
            <option value="all">All</option>
            {coins.map((c) => <option key={c} value={c}>{c}</option>)}
          </select>
        </label>
        <button onClick={onRefresh} disabled={loading} aria-busy={loading}>
          {loading ? <><span className="spinner" /> Refreshing…</> : "Refresh"}
        </button>
        {data && <span className="muted">As of {fmtDate(data.generated_at)} UTC</span>}
        <span className="muted count">{rows.length} open order{rows.length === 1 ? "" : "s"}</span>
      </section>

      {(error || failed.length > 0) && (
        <div className="banners" role="alert">
          {error && <p className="banner bad">Could not load open orders: {error}</p>}
          {failed.map((x) => <p key={x.name} className="banner warn">{x.name}: {x.error ?? "could not load open orders"}</p>)}
        </div>
      )}

      {noneConfigured ? (
        <div className="card empty">
          <h2>No exchange connected</h2>
          <p className="muted">Add a read-only API key to see your open orders.</p>
          <button className="primary" onClick={onAddKeys}>Add API keys</button>
        </div>
      ) : (data || loading) && (
        <div className="table-wrap">
          <OrdersTable orders={rows} loading={loading && !data} empty="No open spot orders" />
        </div>
      )}

      {warnings.length > 0 && (
        <details className="note warn">
          <summary>⚠ {warnings.length} part{warnings.length > 1 ? "s" : ""} incomplete</summary>
          <ul>{warnings.map((w) => <li key={w}>{w}</li>)}</ul>
        </details>
      )}
      <p className="note muted">Spot orders only, read live from the exchanges. Stop orders wait for their stop price.</p>
    </>
  );
}

// --- statistics ---------------------------------------------------------------------

const TRADE_SERIES: Series[] = [{ name: "Bought", cls: "s1" }, { name: "Sold", cls: "s2" }];
const TRANSFER_SERIES: Series[] = [{ name: "Deposits", cls: "s1" }, { name: "Withdrawals", cls: "s2" }];

function Statistics({ txs }: { txs: Dashboard["transactions"] }) {
  const [months, setMonths] = useState(24);
  const s = useMemo(() => activityStats(txs), [txs]);
  const flows = useMemo(() => monthlyFlows(txs, months), [txs, months]);
  const label = (m: string) => new Date(`${m}-01T00:00:00Z`).toLocaleDateString("en-US", { month: "short", year: "2-digit", timeZone: "UTC" });
  const usd0 = (v: number) => fmtUsd(v).replace(/\.\d+$/, "");

  return (
    <>
      <section className="tiles">
        <Tile label="Trades" sub={`${s.buys} buys · ${s.sells} sells`}>{s.trades}</Tile>
        <Tile label="Bought for">{usd0(s.boughtUsd)}</Tile>
        <Tile label="Sold for">{usd0(s.soldUsd)}</Tile>
        <Tile label="Transfers" sub={`${s.deposits} in · ${s.withdrawals} out · ${s.moves} between exchanges`}>{s.deposits + s.withdrawals + s.moves}</Tile>
        <Tile label="Most traded" sub={s.mostTraded ? `${s.mostTraded.trades} trades` : undefined}>{s.mostTraded?.coin ?? "—"}</Tile>
        <Tile label="Active since">{s.first ? new Date(s.first).toLocaleDateString("en-US", { month: "short", year: "numeric", timeZone: "UTC" }) : "—"}</Tile>
      </section>

      <section className="filters">
        <label>Range
          <select value={months} onChange={(e) => setMonths(Number(e.target.value))}>
            <option value={12}>12 months</option>
            <option value={24}>24 months</option>
            <option value={60}>5 years</option>
          </select>
        </label>
      </section>

      <div className="card">
        <h2>Monthly buys and sells (USD)</h2>
        <BarChart data={flows.map((f) => ({ label: label(f.month), values: [f.bought, f.sold] }))} series={TRADE_SERIES} fmt={usd0} />
      </div>
      <div className="card">
        <h2>Monthly deposits and withdrawals (count, moves between your exchanges excluded)</h2>
        <BarChart
          data={flows.map((f) => ({ label: label(f.month), values: [f.deposits, f.withdrawals] }))}
          series={TRANSFER_SERIES}
          fmt={(v) => (Number.isInteger(v) ? String(v) : "")}
          height={200}
        />
      </div>
    </>
  );
}
