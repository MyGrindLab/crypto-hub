# frontend: React 19 · TypeScript · Vite

Single-page app over the backend API (Vite proxies `/api` to the `backend` service). No router or UI library:
tabs are `#hash` based, charts are hand-written SVG.

- `src/App.tsx`: auth gate (`Login`), header (sync status, polls `GET /api/sync` while a sync runs), exchange chips + filter,
  tabs: Overview (portfolio chart with a time range), Holdings (sortable/searchable), Activity (filters, time range, paging), Statistics, Settings.
- `src/CoinPanel.tsx`: per-coin side panel (P&L tiles, trades-vs-average scatter, per-exchange split, operations).
- `src/Settings.tsx`: per-user exchange API keys, change password (`POST /me/password`; signs out other devices),
  delete account. `src/Login.tsx`: sign in / create account.
- `src/api.ts`: fetch wrapper, bearer token in `localStorage`; a 401 throws `Unauthorized` and returns to login.
- `src/charts.tsx`: `LineChart`, `BarChart` (grouped), `ScatterChart`, all with hover tooltips. Series colors are the
  `--series-1/2` CSS variables (blue/orange, validated for light and dark; not the good/bad status colors).
- Dates are shown in the viewer's time zone (`fmtDate`, `fmtLocalTime`, chart axes); time filters use `RangeFilter` (`src/ui.tsx`):
  presets or a custom `datetime-local` from/to, turned into `[from, to)` epoch bounds by `rangeBounds()`.
- `src/summary.ts`: `kind()` (a transfer with a `counterpart` is a `move` between the user's exchanges, not a deposit/withdrawal),
  merge rows across exchanges, unrealized P&L from the backend's time-ordered cost ledger (`avg_cost`), filters, formatting. Nothing derived from sales is shown (realized P&L, avg sell, sold totals; `realized_usd`/`sell_usd` are still in the API): sales aren't reliably in the exchanges' history. `src/stats.ts`: monthly flows,
  movers, activity stats, coin trade points, sorting. Both pure and tested (`*.test.ts`).
- `src/types.ts`: the API contract; keep in sync with `backend/app/dashboard.py` + `main.py`.

Plain CSS (`src/styles.css`, light/dark via `prefers-color-scheme`). Phones (≤640px: end of `styles.css` + `usePhone()` in `src/mobile.tsx`, keep the two breakpoints equal): tabs become a fixed bottom bar with icons, `HoldingList`/`TxList` render instead of the wide tables, healthy exchange chips are hidden (`.quiet`), sign out moves to Settings, inputs are 16px (no iOS zoom). Charts use pointer events (touch); long series are drawn through `thin()`. `public/manifest.webmanifest` + meta tags in `index.html` make it installable to the home screen.

Commands: `make test-frontend` (vitest) · `make lint-frontend` (tsc) · `make up-frontend` → http://localhost:5173.
