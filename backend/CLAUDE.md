# backend: Python 3.12 · FastAPI · ccxt · SQLAlchemy · PostgreSQL

Multi-user, read-only aggregator of Binance / OKX / Bybit account history, persisted in a database.

- `app/db.py`: models + `configure()` (`DATABASE_URL`, PostgreSQL via psycopg 3; tables are created on start, no
  migration tool). Millisecond timestamps are `BIGINT` (they overflow `INTEGER`). Every user-owned table has `user_id`; **every query must filter on it**. `prices` and
  `price_history` (daily USD close per coin; NULL = no candle that day, not asked again) are shared (public market data) and written with `ON CONFLICT` upserts, since syncs of different users can race. Adding a column to an existing table needs a manual migration (`create_all` won't).
- `app/security.py`: scrypt passwords (`scrypt$N$salt$hash`, N=2^17; old 3-part hashes upgraded on login; unknown users
  cost a hash too), login tokens (only their sha256 is stored, expire after `TOKEN_TTL_DAYS`), Fernet encryption of API
  keys (`APP_SECRET`, required in production; else a key generated once into `$DATA_DIR/secret.key`).
- `app/sync.py`: `sync_user()` runs `exchanges.collect` per exchange in parallel and upserts by transaction id. The first
  sync walks `HISTORY_DAYS`; later ones start at `history_until − OVERLAP_MS` (or the oldest pending transfer).
  `history_until` only advances when deposits, withdrawals and trades all succeeded. Binance trades are searched per pair:
  between daily full scans (`FULL_SCAN_MS`) only coins whose balance moved or were transferred. A failing exchange keeps its
  last good data. `start_sync()` = background thread per user (a call during a running sync queues one more run); `scheduler()` re-syncs everyone every `SYNC_INTERVAL_MINUTES`.
  After storing, `fill_price_history()` fetches the daily prices the user's history needs (`needed_prices()`: quotes of non-USD trades,
  fees in third coins, deposited coins) from public `<coin>/USDT` daily candles (`exchanges.daily_closes`), exchange by exchange until every day has a price;
  a day is stored as NULL only if every exchange was asked without an error, and re-asked after `GAP_RETRY_MS` (7 days);
  today is never stored.
  A failure there is logged, never fails the sync.
- `app/exchanges.py`: ccxt clients (`make_client`, spot by default; ccxt's Bybit default is futures), fetching,
  normalization to one transaction shape (`deposit | withdrawal | buy | sell`). Long history is walked in per-exchange
  time windows (`WINDOW_DAYS`, `MAX_DAYS`): Binance transfers 90d, Bybit transfers 30d / trades 7d (max 2y). OKX trades
  come one per order from the order archive (`_okx_orders`, read in full every sync: fills only cover 90 days); OKX's
  renamed swapped instruments (`GRAMOFF2026061601`) fold under the new ticker in `canonical()`. Unlisted
  calls (OKX) page backwards from now. Balances = main + funding wallets + Earn (`EARN`; Binance `LD<coin>` mirrors
  dropped). Prices: public `<coin>/USDT` tickers. Only the balance call is fatal; other failures become `warnings`.
- Read-only is enforced and fails closed: `exchanges.write_permissions()` asks each exchange (Binance `apiRestrictions`:
  any truthy flag outside `BINANCE_READ_FLAGS`, or no `enableReading`; OKX `perm` must equal `read_only`; Bybit
  `readOnly` must be 1) and a missing answer is a refusal. `check_key()` (balance call + check) runs on `PUT /api/keys`
  and `make import-keys`; `ensure_read_only()` before every sync.
- Renamed coins: `COIN_ALIASES` (old -> new ticker, e.g. TON -> GRAM) folds history and balances under the new ticker.
- `app/dashboard.py`: one user's payload from the DB: per-(exchange, coin) additive totals, transactions with `cost_usd`,
  value `snapshots`. `match_transfers()` pairs a withdrawal with a deposit on another of the user's exchanges (same txid,
  else same coin, amount within fee + 0.2%, arriving within 12h; closest first) and sets `counterpart` on both; matched
  amounts go to `moved_in/moved_out` instead of `deposited/withdrawn`. Computed on read, so no stored state.
  `cost_ledger()` walks each coin's history in time order across all exchanges (moves ignored): buys add USD cost + fee, outside
  deposits enter at their day's price, sells book `realized_usd`/`realized_qty` on their exchange's row against the running
  average cost, withdrawals remove coins at average cost; coins of unknown cost never enter. `avg_cost` (per coin, same on every
  row) is what the current holding cost. `Rates`: day close from `price_history`, else the current price within 2 days; a
  non-USD quote with no day price falls back to today's. Unrealized P&L is derived in the frontend after merging exchanges.
- `app/main.py`: `POST /api/auth/{register,login,logout}`, `GET /api/auth/config` (is sign-up open:
  `ALLOW_REGISTRATION`), `GET|DELETE /api/me` (delete needs the password; cascades everything), `POST /api/me/password` (current password, same limits; 403 if wrong; signs out other sessions), `GET|PUT|DELETE /api/keys[/{exchange}]` (PUT
  checks the key with one balance call, then starts a sync), `GET|POST /api/sync`, `GET /api/dashboard`. Auth: `Bearer` token.
  Failed logins / sign-ups are counted in `auth_attempts` (DB, so shared by API workers): 5 per username, 20 per IP per
  15 min; 5 sign-ups per IP per hour. Middleware adds `nosniff`, `DENY`, `no-store` headers. `APP_ENV=production` turns
  off `/docs` and requires `APP_SECRET`.
- `app/cli.py`: `make import-keys USER_NAME=<u>` checks and copies keys from env (`ENV_CREDENTIALS`, loaded only into the
  `cli` tools container) into a user's account; `make prod-user USER_NAME=<u>` creates an account (asks the password).

Env: `DATABASE_URL`, `DATA_DIR` (/data, holds `secret.key`), `APP_SECRET`, `APP_ENV`, `ALLOW_REGISTRATION` (true),
`TOKEN_TTL_DAYS` (30), `HISTORY_DAYS` (1825), `SYNC_INTERVAL_MINUTES` (15), `SYNC_CONCURRENCY` (2).
Dependencies are pinned exactly in `requirements*.txt`: bump deliberately, then `make check`.
Keys must be **read-only**.

Commands: `make test-backend` · `make lint-backend` · `make fmt` · `make sh-backend` · `make migrate`.
Tests use a fake ccxt client and a real PostgreSQL: `make test-backend` starts `db`, tests create and use a separate
`crypto_hub_test` database, tables truncated per test (`tests/conftest.py`). They never touch the exchanges.
`tests/test_dashboard.py`: exchange fetching + summary; `tests/test_storage.py`: incremental sync, users, HTTP API;
`tests/test_transfers.py`: transfer matching; `tests/test_security.py`: auth limits, key checks, lock, worker.
Tests set `security.SCRYPT_N` low for speed.
