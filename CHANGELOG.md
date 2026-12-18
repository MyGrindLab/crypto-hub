# Changelog

All notable changes to this project. Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/).

Every `/feature` and `/fix` run adds **one line** under `[Unreleased]` before the PR is opened — short, user-facing, and written for someone reading the release notes, not the diff. Implementation detail belongs in the PR's agent trace.

## [Unreleased]

### Added
- Phone redesign: slim sticky header, tab icons, a headline portfolio value, holdings and activity as card lists grouped by day, foldable filters, coin details as a sheet; data refreshes when you come back to the app
- Phone layout: tabs in a bottom bar, tables keep only the key columns, tiles in two columns, charts respond to touch; can be added to the home screen as an app
- CI runs backend (ruff, pytest against PostgreSQL via uv) and frontend (typecheck, Vitest, build) checks on every push to a pull request, Dependabot's included
- Portfolio dashboard across Binance, OKX and Bybit: holdings, USD value, average buy price and P&L per coin, with deposit/withdrawal/trade history (read-only API keys)
- User accounts with their own encrypted, enforced read-only API keys (with a how-to per exchange) and portfolios; history is stored in PostgreSQL and synced incrementally in the background, with charts, statistics and a per-coin detail view
- Transfers between your own exchanges are recognised (same on-chain tx id, or same coin and amount within hours) and shown as moves, not as money in or out
- Background sync of every account every 15 minutes (`SYNC_INTERVAL_MINUTES`), in its own worker container
- Production setup (`make prod-up`): nginx with security headers, non-root read-only containers, secrets from `.env.prod`, sign-up closable, admin `make prod-user`
- Delete your account and everything stored for it from Settings
- Change your password from Settings (signs out your other devices) ([#14](https://github.com/MyGrindLab/crypto-hub/pull/14))
- Last sync time is shown in your own time zone; background sync now runs every 15 minutes
- Pick a time range (24h to 1y, all, or custom date and time) for the portfolio value chart, with the change over that range; Activity gets the same picker, and all dates and charts now show your own time zone
- Browser tab icon (favicon) ([#14](https://github.com/MyGrindLab/crypto-hub/pull/14))
- CI builds the backend and frontend images on every merge to master, pushes them to GHCR and deploys them to the GrindLab cluster through Argo CD (https://crypto-hub.bison-luma.ts.net, tailnet only)
<!-- - New capability, one line, with the PR and Jira key: `Health endpoint at /healthz ([#12](...), PROJ-123)` -->

### Changed
- Sales are no longer summarised (realized P&L, average sell price, sold totals, sell charts): the UI shows each coin's average buy price and whether today's price is above or below it
- Security: keys are refused unless the exchange positively confirms they're read-only (also on `make import-keys`); sign-ins expire after 30 days; failed sign-ins and sign-ups are rate-limited; stronger password hashing; the running app no longer loads keys from `infrastructure/.env`; dependencies pinned

### Fixed
- A key saved while another exchange was still syncing now gets its own sync instead of waiting for the hourly one
- A removed exchange no longer reappears if a sync was running; deposits/withdrawals without an id no longer overwrite each other; production refuses to start with a malformed `APP_SECRET`
- The frontend now builds and tests on x86-64 (CI and the cluster), not only on ARM: the lockfile lists the native build tools for every platform
- Realized and unrealized P&L now follow your trades in time order: a sale is measured against what the coins cost up to then (a later buy no longer changes it), after fees; trades quoted in BTC/ETH/EUR, fees in other coins and deposits from outside are valued at that day's price instead of today's
- OKX trades older than 90 days now show up (read from OKX's order archive), including TON bought there before the GRAM swap, so those coins get their buys and cost
<!-- - The bug as the user experienced it, not the patch: `Login no longer crashes on an empty email ([#13](...), PROJ-124)` -->
