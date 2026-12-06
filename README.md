# Crypto Hub

One dashboard for your **Binance, OKX and Bybit** accounts: current holdings and their USD value, average buy
price and profit/loss per coin, statistics and charts, plus the deposit / withdrawal / buy / sell history behind them. Transfers between your own
exchanges are matched and shown as moves, so deposit and withdrawal totals mean money in and out.
**Read-only** API keys. Multi-user: each account has its own keys and its own portfolio.

```
make up        # → http://localhost:5173 : create an account, then paste your read-only keys in Settings
make check     # lint + tests
```

Already have keys in `infrastructure/.env`? Sign up in the UI, then `make import-keys USER_NAME=<your username>`
checks them (working + read-only) and copies them, encrypted, into your account. The running app never loads that
file: delete the values from it afterwards.

- Backend: Python, FastAPI, ccxt, SQLAlchemy + PostgreSQL 17, see `backend/CLAUDE.md`. Frontend: React, Vite, see `frontend/CLAUDE.md`.
- **Data is kept in PostgreSQL** (the `db` service, `db-data` volume, not exposed outside Docker; `make psql` opens a
  shell). `make down` keeps it, `make clean` deletes it. Back up `backend-data` with it: it holds the key encryption secret.
  The first sync of an exchange loads `HISTORY_DAYS` (default 1825 = 5 years, ~1 min); later syncs only fetch what is
  new (~20 s). The `worker` container syncs every user every `SYNC_INTERVAL_MINUTES` (default 15), and **Sync now**
  syncs at once; a Postgres lock keeps one sync per user at a time. History stays even after an exchange stops
  serving it.
- Only **read-only** keys are accepted: the exchange is asked for the key's permissions when it is saved and on every
  sync, and a key is refused unless the exchange positively says it is read-only. Settings has an ⓘ guide per exchange.
- API keys are stored encrypted (Fernet). The encryption key is `APP_SECRET`, or generated once into the data volume.
  Passwords: scrypt (N=2^17). Sign-ins last `TOKEN_TTL_DAYS` (30). Failed sign-ins are limited (5 per username, 20 per
  address per 15 min), sign-ups 5 per address per hour. Settings → Delete account removes everything stored.
- UI: Overview (value, P&L, value over time, allocation, top gainers/losers, split by exchange), Holdings (sortable,
  searchable; click a coin for its trades chart and history), Activity (filters, date range, search, paging),
  Statistics (monthly buys/sells and transfers), Settings (API keys).
- Dev ports are bound to `localhost` only.
- Balances include Earn (Binance Simple Earn, OKX Simple/On-chain Earn, Bybit Flexible/On-chain; Bybit's key needs the Earn read permission).
- Renamed coins are merged under the new ticker (`COIN_ALIASES` in `backend/app/exchanges.py`, e.g. TON → GRAM).
- Limits: spot trades only (no futures or convert). Exchanges cap how far back their APIs go:
  Bybit trades 2 years; OKX trades come from its order archive, which reaches back further than its 90-day trade list. Coins bought earlier (or received via Convert, card purchase or Earn rewards) show no average buy price.
  Binance trades are found per pair, for coins you hold or have moved, against USDT/USDC/FDUSD/BTC/ETH/BNB/EUR.
- P&L uses the average-cost method in USD; trades quoted in BTC/ETH/EUR are converted at today's price.

## Production

`infrastructure/docker-compose.prod.yml`: nginx (`web`, the built UI + `/api` proxy, security headers incl. CSP),
`backend` (2 uvicorn workers), `worker` (background sync), `db`. Containers run as non-root with read-only filesystems
and dropped capabilities; API docs are off; only `web` publishes a port.

```
cp infrastructure/.env.prod.example infrastructure/.env.prod   # git-ignored
make secret            # run twice: POSTGRES_PASSWORD and APP_SECRET in .env.prod
make prod-up           # → http://127.0.0.1:8080
make prod-user USER_NAME=<you>   # sign-up is closed by default (ALLOW_REGISTRATION=false)
make prod-ps · make prod-logs S=worker · make prod-down
```

- **TLS:** `web` speaks plain HTTP on `WEB_BIND` (127.0.0.1:8080). Put a TLS proxy in front, e.g. Caddy:
  `your.domain { reverse_proxy 127.0.0.1:8080 }`, then uncomment HSTS in `infrastructure/nginx.conf`. Behind a proxy,
  also set nginx `real_ip` so rate limits see the client address.
- **Back up** the `db-data` volume (`pg_dump` via `make prod-psql`) and, separately, `APP_SECRET`: without it the stored
  API keys can't be decrypted.
- Production has its own database (separate from dev). Users add their keys again there.

### Kubernetes (GrindLab cluster, https://crypto-hub.bison-luma.ts.net, tailnet only)

Merging to `master` runs `.github/workflows/{backend,frontend}-docker.yml`. They build the `prod` targets, push
`ghcr.io/mygrindlab/crypto-hub-{backend,frontend}:<sha>` and write the tag into `MyGrindLab/argo-cd`
(`apps/crypto-hub/kustomization.yaml`). Argo CD then rolls it out. This needs the repository secret `GITOPS_DEPLOY_KEY`,
a write deploy key of `MyGrindLab/argo-cd`. The manifests, settings, k8s nginx config, secrets and the PostgreSQL
database live in that repo (see its `docs/cluster-setup.md`). To roll back, revert the deploy commit there.
Create a user: `kubectl -n crypto-hub exec -it deploy/backend -- python -m app.cli create-user <name>`.

---

# app-base (template notes)

A **base repo you fork** to start a new full-stack project with the Claude Code setup already baked in. The config lives in `.claude/` + `.mcp.json` and travels with every fork — no plugin, no install step. Fork it, run `/init-project`, and you immediately have `/feature`, `/fix`, a containerized dev environment, and the Jira + Playwright MCP servers.

## How to use it

1. **Fork / "Use this template"** on GitHub → new project repo.
2. Clone it and open Claude Code in the repo. You need **Docker** — nothing else.
3. Run `/mcp` once to authenticate Jira (OAuth).
4. Run `/init-project <link to your project description page>` — reads the doc and fills in `CLAUDE.md`, `README.md`, a `CLAUDE.md` per component, and the `Makefile`/compose placeholders. A Jira key (`/init-project KAN`) or a one-sentence description works too.
5. Run `/install-github-app` once to enable the `@claude` GitHub Action (installs the app + `ANTHROPIC_API_KEY` secret).
6. Start building: `/feature <your first task>`. The first feature is usually scaffolding a component — `devops` fills in `infrastructure/` and the matching `Makefile` targets, and from then on `make up` runs the stack.

That's the whole setup. Everything below is what you get.

## Structure

```
frontend/      UI — required                    → frontend-react
backend/       API + domain logic               → backend-go | backend-python
infrastructure/         docker-compose + Dockerfiles     → devops
Makefile       one entry point for everything   → devops
CHANGELOG.md   one line per feature/fix
```

The directories and the `Makefile` target names are the agreed **structure**; the components themselves are scaffolded later, per project. Nothing here presumes a framework — anything meant to be filled in later ships as a **template**, with placeholders rather than a plausible-looking guess.

**Everything runs in Docker.** No node, go, or python on your machine — the `Makefile` shells into containers for every build, test, lint, and migration. Each component stays independently runnable (`make up-frontend`, `make up-backend`), and `infrastructure/` + the `Makefile` are `devops`-owned: other agents *request* a new dependency or service, they never install one on the host. A change that only works outside the container is a broken change.

```
make help          # list the interface
make up            # run the whole stack
make test-backend  # one component's suite, in its container
make check         # lint + test — the pre-PR gate, identical to CI
```

The Makefile ships as a skeleton: `make help` already lists the full interface, and every unfilled target exits with a pointer instead of pretending to work. `devops` fills in the bodies when `infrastructure/` is scaffolded.

## Mixture of experts — why it stays cheap on tokens

| Layer | In context | Cost | Holds |
|-------|-----------|------|-------|
| root `CLAUDE.md` | always | high | only facts true for the **whole** repo |
| `<component>/CLAUDE.md` | only while working in that component | cheap | its stack + make targets |
| skills (`/feature`, …) | just the 1-line description until invoked | ~free | workflows |
| subagents (experts) | isolated window; only a summary returns to the main thread | cheap | role knowledge |

**The split.** Because the root file is paid for on every message, it holds only what's true everywhere: the layout table, the Docker-only rule, `make check`, the PR rule. Once a component is scaffolded, its framework and test commands go in `frontend/CLAUDE.md` / `backend/CLAUDE.md`, which load only when Claude touches that subtree. Rule of thumb: **if a fact is false for any component, push it down.** `/init-project` does this split for you.

Roles live in **subagents**, not the main prompt — so having several experts costs almost nothing until one runs. Each agent's `model:` is tunable (bump the architect to Opus for hard designs, drop cheap agents to Haiku).

## What's inside `.claude/`

**Skills (your slash commands)** — each takes **a Jira key _or_ a free-text description**:
- `/feature <task-number | description>` — new behavior → 100% green + human-verified tests → reviewed PR
- `/fix <task-number | description>` — broken behavior → 100% green + human-verified tests → reviewed PR
- `/init-project <confluence-url | KAN | description>` — run once per fork. **Paste the link to your project description page** (Confluence page, tiny `/wiki/x/` link, or space overview) and it reads the doc — following one level of child pages when the page is an index — for purpose, scope, component breakdown, and intended stack. Give it a Jira key instead (or as well) and it adds the project's components and issue history. It checks all of that against what's actually in the repo, then writes the docs, fills the `Makefile`/compose placeholders, and drops the template parts you don't use. Read-only on Jira/Confluence; shows you the diff before committing, and leaves anything it can't verify as an open question rather than inventing it.

**Backlog, docs, and prod** — Jira and Confluence are usually **shared across several projects**, so each repo records its own identifiers in `.claude/docs/project.md` (Jira key + **project label**, Confluence root page + title prefix, prod URL + critical journeys). Every issue gets the project label and every search is scoped by it. The file ships as a template; the first skill that needs a value asks for it and writes it in.
- `/jira-task <description> [bug|story|task]` — one issue in the standard format (`.claude/docs/jira-task-format.md`): typed, labeled, prioritized, with repo-grounded description and checkable acceptance criteria. Duplicate-checks first; shows the draft before creating.
- `/analyze-project [area | focus]` — read-only audit for bugs, security, performance, test gaps, tech debt, infra/DX. Every finding needs file:line evidence and is re-verified; you approve the list before anything is filed.
- `/docs-update [page | topic]` — keeps a managed Confluence page tree (Overview, Architecture, Components, Runbook, API, Release notes) in sync with the code. Only edits pages carrying its marker line; human-owned pages get a comment instead; never deletes.
- `/prod-check [journey | focus]` — exploratory, **read-only** check of live prod via Playwright: console errors, failed requests, broken links, mobile layout, a11y, slow pages, optional read-only `kubectl logs`. Reproduces each problem twice, then files confirmed bugs with evidence. Never submits a form that changes data.

`/feature` and `/fix` both run: **1.** understand the task (Jira MCP if given a key, else the description) → **2.** subagents work in containers → **3.** test to 100% green, then *you verify the test code* → **4.** changelog line + push + open PR with an agent trace, labeled `ready_for_review` → **5.** *you* approve/merge → **6.** Jira status updates (when there's a linked task).

### `/feature` vs `/fix` — different leads, on purpose

|  | `/feature` — **architect-led** | `/fix` — **qa-led** |
|--|-------------------------------|---------------------|
| starts with | design & task split | reproduction & diagnosis |
| then | implementers build to the contract | qa hands a **bug report** to the owning implementer |
| qa-tester's job | write the tests | prove the bug, write the failing test, verify the fix |
| who writes the patch | the implementer agent | the implementer agent — **never qa** |

In `/fix`, nobody writes a patch until qa-tester has reproduced the bug in the containers and produced a report the implementer doesn't have to re-investigate: symptom, exact repro steps, expected vs actual, **root cause at file:line**, the failing test and how to run it, trimmed evidence, and blast radius. The implementer fixes the root cause and doesn't touch that test — it's the contract between them. Diagnosis and repair stay separate jobs, so the test that proves the fix was written by someone who hadn't yet committed to a fix. If it can't be reproduced, that's reported as a finding, not papered over with a guess.

**Subagents (experts)**
- `architect` — designs the app/feature and distributes tasks across the agents
- `backend-go` · `backend-python` — backend logic (`backend/`)
- `frontend-react` — frontend logic (`frontend/`, React + TypeScript)
- `qa-tester` — writes tests (unit/integration/E2E via Playwright MCP); reproduces and diagnoses bugs, then hands them off
- `devops` — `Makefile` + `infrastructure/`, CI/CD, Kubernetes/Helm, Argo GitOps

**MCP servers** (`.mcp.json`)
- `atlassian` — Jira/Confluence over OAuth (run `/mcp` once per fork; no secrets in the repo)
- `playwright` — browser automation for E2E checks

**Hooks** (`.claude/settings.json` + `.claude/hooks/`) — block direct pushes to main and destructive commands; auto-format edited files.

**GitHub Action** (`.github/workflows/claude.yml`) — pre-wired `anthropics/claude-code-action@v1`. Mention **`@claude`** in any issue or PR comment and it answers questions or implements changes. Needs the one-time `/install-github-app` (or an `ANTHROPIC_API_KEY` repo secret).

## What every run leaves behind

Two artifacts per `/feature` or `/fix`, spec'd in `.claude/docs/run-report.md`:

- **A `CHANGELOG.md` line** (committed) under `[Unreleased]` — the user-visible change, written for release notes: *"Login no longer crashes on an empty email"*, not *"add null check in validateEmail()"*.
- **An agent trace** posted as a PR comment (not committed — traces describe one run, and committing them turns the repo into a log). Capped at ~50 lines, no diffs: the task as interpreted, the architect's plan *or* qa's diagnosis, a **who-changed-what table** (agent → files → why), the containerized commands that verified it, and any non-obvious decisions or open items.

The point of the trace is that a reviewer can see **how** the change was produced — who analyzed what, how it was split, who touched which files — without re-deriving it from the diff. It's required to be honest: a reproduction that failed or a task handed back and redone gets recorded, because a trace where everything always went perfectly is one nobody reads twice.

## The autonomy contract
`/feature` and `/fix` run autonomously *between* two human gates: **(1)** you verify the test code before the PR is opened, and **(2)** you approve/merge the PR. Everything in between — reading the task, planning, coding, getting to 100% green, opening the auto-reviewed PR, updating Jira — is hands-off. Nothing lands on `main` without you.

## Extending later
Adding another expert (e.g. `mobile`, `data-engineer`) is just dropping a new `agents/<name>.md`; the architect will distribute tasks to it and the skills will delegate. Give it a home directory and a `Makefile` target so it stays inside the container rule. Per fork, delete the backend agent you don't use (Go *or* Python).
