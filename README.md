# Chainstack Compare: RPC probes

Vercel cron functions that probe RPC providers across blockchains and regions and push the results to Grafana Cloud. The data feeds [Chainstack Compare](https://compare.chainstack.com/?utm_source=github&utm_medium=referral&utm_campaign=compare-dashboard-functions); the page itself lives in [performance-tool-client](https://github.com/chainstacklabs/performance-tool-client).

📊 [Live dashboard](https://chainstack.grafana.net/public-dashboards/65c0fcb02f994faf845d4ec095771bd0?orgId=1) | 📚 [Documentation](https://docs.chainstack.com/docs/chainstack-compare-dashboard?utm_source=github&utm_medium=referral&utm_campaign=compare-dashboard-functions)

Chains: Ethereum, Base, Arbitrum, BNB Smart Chain, Solana, Hyperliquid, Robinhood, Arc.
Regions: Europe (lhr1 in the UK for Ethereum, fra1 in Germany for the other chains), US West (sfo1 for Ethereum, pdx1 for the other chains), Singapore (sin1), Tokyo (hnd1). Each `vercel.<region>.json` lists the chains its region probes.

## What gets measured

Most series share the metric `response_latency_seconds` and differ by the `metric_type` tag:

- `response_time`: latency of each RPC method per provider, and on the EVM chains except Hyperliquid the time a new block takes to arrive over WebSocket. A failed call is written as `0` with `response_status="failed"`, except HTTP 401, 403, 404 and 429, which write nothing.
- `block_number`, `block_lag`, `head_answered`: the head each provider reports, and from a reading of every provider at the same moment, how many blocks each is behind the highest head and whether it answered.
- `balance_observed` (EVM) and `account_observed` (Solana): a hash of what each provider returns for a fixed account at an older block. Matching hashes mean the providers agree.
- `balance_verified`, `balance_observed_verified`, `verifier_status`: on Ethereum, Arbitrum, BNB Smart Chain and Robinhood, the same balance proven with `eth_getProof` against a stateRoot several providers agree on, each provider's answer at that block, and the outcome of the round.

Two more metrics: `transaction_landing_latency` for the Solana landing test, and `probe_route_seconds` with the connect time, RPC time and peer IP of the Chainstack probes, which the public dashboards don't show.

Metrics are pushed in Influx line protocol. Outside production (`VERCEL_ENV` not `production`) every metric name gets a `dev_` prefix.

## Architecture

```mermaid
flowchart TB
    subgraph Vercel["Vercel"]
        subgraph Regional["Every region"]
            READ["api/read/*
                 every 3 min"]
        end
        subgraph Fra["fra1 only"]
            STATE["api/support/update_state
                  every 15 min"]
            VERIFY["api/support/verify_state
                   every 15 min"]
            TX["api/write/solana
               every 15 min"]
        end
        BLOB[("Blob storage")]
    end
    RPC["RPC providers"]
    GRAFANA["Grafana Cloud"]
    STATE <--> RPC
    STATE --> BLOB
    BLOB --> READ
    READ <--> RPC
    VERIFY <--> RPC
    TX <--> RPC
    READ --> GRAFANA
    VERIFY --> GRAFANA
    TX --> GRAFANA
```

`update_state` stores a recent block, an older block and a transaction hash per chain in Vercel Blob, so every region queries the same data. `verify_state` picks its own block and does not use the store.

The Grafana dashboards, including the provider score panel, are kept in [`dashboards/`](./dashboards) with a sync tool. See its README.

## Configuration

Environment variables are listed in [`.env.local.example`](.env.local.example): Grafana push credentials, `CRON_SECRET`, Vercel Blob credentials, and `SOLANA_PRIVATE_KEY` for the landing test.

Every cron endpoint runs only when the request carries `Authorization: Bearer <CRON_SECRET>`, which Vercel cron sends. If `CRON_SECRET` is not set, every request is rejected. `SKIP_AUTH=true` turns the check off for local runs.

Endpoints go in the `ENDPOINTS` environment variable as JSON in the shape of [`endpoints.json.example`](endpoints.json.example). Each provider entry has:

- `blockchain`: chain name, case-insensitive
- `name`: provider label in metrics
- `http_endpoint`: HTTP RPC URL
- `websocket_endpoint`: optional, WebSocket URL for the new-block latency
- `tx_endpoint`: optional, Solana only; adds a second `<name>_tx` provider for the landing test

Every chain in `BLOCK_OFFSET_RANGES` (`config/defaults.py`) needs a Chainstack entry in each region's `ENDPOINTS`. If one is missing, `update_state` fails for all chains.

## Development

```bash
uv sync
cp .env.local.example .env.local
cp endpoints.json.example endpoints.json

uv run python scripts/local_server.py api/read/arbitrum.py  # serve one function on localhost:8000; api/write sends real transactions
uv run python scripts/verify_state_once.py  # one verifier round against live endpoints; prints the lines, pushes nothing
```

Checks: `uv run ruff format .`, `uv run ruff check .`, `uv run mypy .` (strict). Python 3.10+; Vercel runs 3.12.

The self-checks in `tests/` run offline, with no `endpoints.json` or environment variables. Each one is a script: run it with `uv run python <file>`. It prints `OK: …` or fails.

Before a dependency or `vercel*.json` change, run `uv run scripts/vercel_build_check.py [--config vercel.<region>.json]`. It builds the files a deploy would upload in a temporary directory and imports every function from the bundle, without deploying, pulling environment variables or calling RPC endpoints. It needs the Vercel CLI and a `.vercel/project.json` with any region project's IDs. To create that file without `vercel link` (see Deployment):

```bash
mkdir -p .vercel && vercel api /v9/projects/chainstack-rpc-dashboard-germany --scope chainstack \
  | jq '{orgId: .accountId, projectId: .id, projectName: .name}' > .vercel/project.json
```

### Adding a chain

1. `metrics/<chain>.py`: the chain's own data. For an EVM chain, subclass the shared probes in `common/metric_types.py`: `call_to`/`call_data` for `eth_call`, `probe_address` for `eth_getBalance`, `log_address`/`log_topics` for `eth_getLogs`.
2. `api/read/<chain>.py`: the handler listing them, plus the shared probes that need no chain data (`eth_blockNumber`, receipts, traces).
3. `config/defaults.py`: `BLOCK_OFFSET_RANGES`, which also makes `update_state` fetch the chain.
4. For data correctness on an EVM chain: `VERIFY_BLOCK_OFFSET_RANGES` in `config/defaults.py`, and the chain's entry in `PROBE_ADDRESSES` in `api/support/verify_state.py`.
5. Cron entries in each `vercel.<region>.json` the chain runs in, and in `vercel.json` if fra1 runs it.
6. The chain's endpoints in every region's `ENDPOINTS`, before deploying.
7. The chain's dashboards in `dashboards/`, and the chain in [performance-tool-client](https://github.com/chainstacklabs/performance-tool-client).

A new chain emits nothing until `update_state` has run once, up to 15 minutes after deploy.

## Deployment

Each region is a separate Vercel project. Vercel runs every cron in `vercel.json` in every project, so each region has its own config file with only its crons.

The Vercel CLI doesn't reliably honor `--local-config`, so copy the region file over `vercel.json` before deploying, one line at a time. `--project` picks the project for that deploy without linking the checkout. Keep `--scope chainstack`: without it the CLI uses your default scope, which may hold a project with the same name.

```bash
cp vercel.lhr1.json vercel.json && vercel deploy --prod --scope chainstack --project chainstack-rpc-dashboard-eu-lhr1
cp vercel.fra1.json vercel.json && vercel deploy --prod --scope chainstack --project chainstack-rpc-dashboard-germany
cp vercel.pdx1.json vercel.json && vercel deploy --prod --scope chainstack --project chainstack-rpc-dashboard-us-west-pdx1
cp vercel.sfo1.json vercel.json && vercel deploy --prod --scope chainstack --project chainstack-rpc-dashboard-us-west-sfo1
cp vercel.sin1.json vercel.json && vercel deploy --prod --scope chainstack --project chainstack-rpc-dashboard-singapore
cp vercel.hnd1.json vercel.json && vercel deploy --prod --scope chainstack --project chainstack-rpc-dashboard-japan
git checkout vercel.json
```

Don't switch projects with `vercel link`: `vercel link --yes` also pulls the project's environment variables into `.env.local`, replacing the local file, and appends `.env*` to `.gitignore`.

After a deploy, check that **Settings** > **Crons** in the project lists only the expected crons.

- `update_state`, `verify_state` and the Solana landing test run only in fra1.
- Each `vercel.<region>.json` pins its region with `regions`. It overrides the function region in the project settings, so a wrong setting, or a config deployed to the wrong project, can't label samples with another region.
- US West is probed from two projects: Ethereum from sfo1, the other chains from pdx1. Dashboards and the comparison page treat `sfo1` and `pdx1` as one US West region, which is why their queries match both.
- Europe is probed from two projects as well: Ethereum from lhr1, the other chains from fra1. `update_state` and `verify_state` still cover Ethereum from fra1. The Ethereum dashboards and the comparison page show this region as UK. They merge `lhr1` into the label `fra1`, because other services look it up in the global dashboards.

## License

[Apache 2.0](LICENSE).
