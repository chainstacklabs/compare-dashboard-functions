# AGENTS.md

Vercel cron functions (Python) that probe RPC providers and push the results to Grafana Cloud, plus the Grafana dashboards in `dashboards/`. README.md covers the architecture, configuration, adding a chain and deployment. This file lists the rules and the facts the code doesn't show.

## Checks

Run after every change; all must pass:

```bash
uv run ruff format . && uv run ruff check . && uv run mypy .
(for t in tests/test_*.py; do uv run python "$t" || exit 1; done)
```

The files in `tests/` are offline scripts, not pytest: each prints `OK` or fails. After a dependency, `vercel*.json` or import change, also run `uv run scripts/vercel_build_check.py --config vercel.<region>.json`. In `dashboards/`, run `uv run pytest`. Use `uv run`, not `uvx`: ruff and mypy are pinned in `uv.lock`.

## Rules

- Deploy to Vercel only when the maintainer asks, one region at a time (README.md → Deployment). The crons are production.
- Never run `vercel link`, `vercel env` or `vercel pull`. `vercel link --yes` writes the project's production environment variables into `.env.local` and appends `.env*` to `.gitignore`.
- Push dashboards to Grafana only when the maintainer asks. Grafana is the source of truth: `pull` before editing, then edit the files and `push`. Don't save dashboards in the Grafana UI.
- Build metric names from `MetricsServiceConfig.METRIC_PREFIX`. It is `dev_` unless `VERCEL_ENV=production`, so local runs never write production series.

## Code style

ruff and mypy enforce the rest. These they can't check:

- One way to do each thing. Follow the existing pattern; to change it, change every occurrence in the same PR.
- Annotate a variable only when its type can't be inferred (mypy says so).
- Constants are plain `NAME = value`, with any comment on the line above. Objects that only hold data are dataclasses.
- Log with `logging.x()`, and exceptions with `error_text(e)`: raw error text can hold a provider's key.
- `metrics/<chain>.py` holds the chain's own data. Logic that several chains need goes in the shared probes in `common/`.
- Settings and the chain list live once, in `config/defaults.py`. Derive from them, don't copy them.
- Never make up a value when data is missing: record a failure, or emit nothing if the provider didn't cause it.
- Comments say why, not what.
- Tests cover critical behaviour only. Extend an existing file before adding one, and keep one-off checks out of the repo.

## What the code doesn't tell you

- A changed metric name, tag key or tag value starts a new Grafana series: dashboards show it as a new legend line, and queries on the old one go empty. Check that the emitted lines are unchanged when refactoring probes.
- Failed samples are written as `0` with `response_status="failed"`. Success-rate queries must keep them in the denominator; filtering with `> 0` or `response_status="success"` on both sides turns every success rate, and the score's SR³ term, into 1.0.
- Other services read the public dashboards: they find the provider score as the only `stat` panel and link to dashboards by their public URLs. Keep one `stat` panel per dashboard, and don't recreate a dashboard, since its public URL would change.
- `BLOCK_OFFSET_RANGES` in `config/defaults.py` lists the chains `update_state` must cover: one listed chain without a Chainstack entry in a region's `ENDPOINTS` fails `update_state`, and no chain gets fresh state. A correct local `endpoints.json` proves nothing about production.
- `.vercelignore` is an allow-list. A new top-level path the functions need must be added as `!/<path>`. Production installs the runtime dependencies from `uv.lock`.
- `vercel.json` is a copy of `vercel.fra1.json` that deploys overwrite. Change function settings in every `vercel.<region>.json`.
- With Fluid compute, one process can serve two requests at once, in threads. Anything a request changes at module or class level is shared, so probe handlers refuse a second round while one runs (`_round_lock`).
- Provider HTTP 401/403/404/429 are logged as warnings and write no sample, so they don't lower the success rate. Other probe errors are logged as errors. A Grafana push that fails all attempts makes the cron return 500.
