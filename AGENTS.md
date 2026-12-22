# AGENTS.md

Python-based Vercel Functions that measure RPC node response times across multiple blockchains and push metrics to Grafana via Influx line protocol.

## Commands

```bash
# Code quality (run before completing any task; all four must be clean)
uv run ruff format .
uv run ruff check .
uv run ruff check . --fix
uv run mypy .

# Self-checks: offline, no endpoints.json or env needed; run after changing common/ or metrics/
for t in measurement_gate round_order ws_connection peer_ip block_latency head_snapshot cron_auth state_timeouts; do
  uv run python tests/test_$t.py || break
done

# Local testing
uv run python tests/test_api_read.py    # Read metrics (latency)
uv run python tests/test_api_write.py   # Write metrics (Solana landing rate)
uv run python tests/test_update_state.py  # State update via blob storage
uv run python tests/test_verify_state_e2e.py  # Verifier round against live endpoints; prints lines, no Grafana push

# Vercel build check — run before dependency or vercel*.json changes. Builds a temp copy,
# imports every function from the bundle; no deploy, no env pull, no RPC calls.
uv run scripts/vercel_build_check.py [--config vercel.<region>.json]
```

## Environment Setup

Copy `endpoints.json.example` → `endpoints.json` (used by local tests; loaded into the `ENDPOINTS` env var by `tests/test_*.py`). In production, Vercel reads endpoints from the `ENDPOINTS` env var directly — see `common/metrics_handler.py` and `api/support/update_state.py`.

Create `.env.local` (gitignored) from `.env.local.example`. Leave `VERCEL_ENV` unset locally (see Metric prefix below).

## Key Patterns

**Adding a chain:** follow README.md → "Adding a chain" (all 7 steps, including `VERIFY_BLOCK_OFFSET_RANGES` / `PROBE_ADDRESSES` and every region's `ENDPOINTS`).

**Metric prefix:** `METRIC_PREFIX = "dev_"` when `VERCEL_ENV != "production"`. All metric names must use this prefix to avoid polluting production Grafana.

**Blob storage folders:** `dev-rpc-dashboard` (non-prod) vs `prod-rpc-dashboard` (prod) — same key `VERCEL_ENV` controls this.

**Solana landing rate:** `MetricFactory` creates two instances per endpoint when `tx_endpoint` is provided — one with the base provider name, one with `{provider}_tx`.

**Error handling:** every failed RPC call zeroes the metric with `mark_failure()` and goes through `handle_error()`. HTTP 401/403/404/429 (plan restrictions / rate limits) are logged as warnings, all other errors as errors. That applies to RPC providers only. The Grafana push retries any failure, logs each attempt, and raises after the last one, so a lost push returns 500 from the cron instead of a silent 200; missing Grafana settings raise in production and skip with a warning elsewhere.

**Metrics output:** Influx line protocol — `metric_name,tag1=v1,tag2=v2 value=X`

## Subprojects

**`dashboards/`** — isolated subproject for managing Grafana dashboard JSON definitions. Not deployed to Vercel (Vercel-ignored). Has its own `grafana_sync.py` CLI and `README.md`. Dependencies (`requests`, `python-dotenv`) are self-contained and not part of the main `pyproject.toml`. Do not modify this directory as part of Vercel function work.

## Gotchas

- **Deploy to Vercel only when the maintainer explicitly asks**, one region at a time as README.md → Deployment shows — crons run in production and could be disrupted.
- **Never run `vercel link`, `vercel env` or `vercel pull`.** `vercel link --yes` pulls the project's environment variables into `.env.local`, replacing the local file, and appends `.env*` to `.gitignore`. Deploys pick the project with `--project`; the build check's `.vercel/project.json` is created as README.md → Development shows.
- `.vercelignore` is an allow-list: only `api/`, `common/`, `metrics/`, `config/`, `pyproject.toml`, `uv.lock` and `vercel*.json` are uploaded. A new top-level file or directory the functions need must be added there as `!/<path>`. Vercel installs dependencies from `uv.lock` (runtime group only), so `uv lock` is what changes production versions.
- `endpoints.json` is gitignored; tests will fail without it.
- Each region (fra1, hnd1, pdx1, sin1) has its own `vercel.<region>.json` for multi-region deployments — changes to function config in `vercel.json` usually need to be mirrored there.
- ruff and mypy are locked in the `dev` dependency group (`uv.lock`); run them with `uv run`, not `uvx`, so everyone gets the same versions and mypy sees the installed packages' types. Upgrade with `uv lock --upgrade-package ruff`.
- `SUPPORTED_BLOCKCHAINS` in `api/support/update_state.py` is a completeness check, not a filter. If any listed chain has no Chainstack entry in a region's `ENDPOINTS` env var, `update_state` raises `MissingEndpointsError` and returns 500, so no chain in that region gets a state refresh. When adding a chain, add its endpoints to every region's `ENDPOINTS` before deploying the code. A correct local `endpoints.json` proves nothing about production.
- A new chain's read cron emits nothing until `update_state` has written its state once (up to 15 minutes after deploy).
- Failed samples are written as `response_latency_seconds = 0` with `response_status="failed"` (`mark_failure()`). Success-rate queries in `dashboards/` must keep them in the denominator: filtering with `> 0` or `response_status="success"` on both sides turns every success rate, and the score's SR³ term, into a constant 1.0.

## Code Style

- Functional programming preferred for utilities
