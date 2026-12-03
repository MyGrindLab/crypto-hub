# frontend: React 19 · TypeScript · Vite

Single-page app over the backend API (Vite proxies `/api` to the `backend` service). No router or UI library:
tabs are `#hash` based, charts are hand-written SVG.

- `src/App.tsx`: auth gate (`Login`), header (sync status, polls `GET /api/sync` while a sync runs), exchange chips + filter,
  tabs: Overview, Holdings (sortable/searchable), Activity (filters, date range, paging), Orders, Statistics, Settings.
- Open orders (`GET /api/orders`, live, not synced): `Home` owns one copy shared by the Orders tab and `CoinPanel`;
  fetched when either opens and the copy is missing or >15 s old (client clock), `Refresh` sends `?refresh=1`.
  Never polled. Per-exchange `error` → `banner warn`; a failed request → `banner bad`. Table is `OrdersTable` in `ui.tsx`.
- `src/CoinPanel.tsx`: per-coin side panel (P&L tiles, trades-vs-average scatter, per-exchange split,
  open orders when there are any, operations).
- `src/Settings.tsx`: per-user exchange API keys. `src/Login.tsx`: sign in / create account.
- `src/api.ts`: fetch wrapper, bearer token in `localStorage`; a 401 throws `Unauthorized` and returns to login.
- `src/charts.tsx`: `LineChart`, `BarChart` (grouped), `ScatterChart`, all with hover tooltips. Series colors are the
  `--series-1/2` CSS variables (blue/orange, validated for light and dark; not the good/bad status colors).
- `src/summary.ts`: `kind()` (a transfer with a `counterpart` is a `move` between the user's exchanges, not a deposit/withdrawal),
  merge rows across exchanges, average-cost P&L, filters, formatting. `src/stats.ts`: monthly flows,
  movers, activity stats, coin trade points, sorting. `src/orders.ts`: open-order filters, filled %, freshness.
  All pure and tested (`*.test.ts`).
- `src/types.ts`: the API contract; keep in sync with `backend/app/dashboard.py` + `main.py`.

Plain CSS (`src/styles.css`, light/dark via `prefers-color-scheme`).

Commands: `make test-frontend` (vitest) · `make lint-frontend` (tsc) · `make up-frontend` → http://localhost:5173.
