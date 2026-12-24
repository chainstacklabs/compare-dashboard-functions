"""Default configuration."""

import os
from typing import ClassVar


class MetricsServiceConfig:
    """Default configuration for metrics collection and processing."""

    IGNORED_HTTP_ERRORS: ClassVar[list[int]] = [
        403,  # Forbidden - usually related to plan restrictions
        429,  # Too Many Requests - rate limit exceeded
        401,  # Unauthorized - if authentication failure is plan-related
        404,  # Not Found - endpoint deprecation or incorrect endpoint
    ]

    # Grafana push settings
    GRAFANA_PUSH_MAX_RETRIES = 3
    GRAFANA_PUSH_RETRY_DELAY = 1
    GRAFANA_PUSH_TIMEOUT = 3

    # Metrics collection settings
    METRIC_REQUEST_TIMEOUT = 55

    # Wall-clock budget for one invocation's collection phase, measured from
    # the START of the handler so it covers the state fetch too. Timed metrics
    # run one at a time (see BaseMetric.serialise_measurement), so the round
    # costs the SUM of its measurements rather than the max. This caps that sum
    # below the 59s function maxDuration, leaving room for the Grafana push —
    # a stuck endpoint loses its own metric, not the whole round. Every metric
    # is bounded by it, including gate-exempt WebSocket ones whose own timeout
    # (METRIC_REQUEST_TIMEOUT) is larger than this budget.
    MEASUREMENT_BUDGET_SECONDS = 45

    # How long a WebSocket probe waits for the next block. Ethereum has a 12s
    # slot, and a missed one leaves 24s between blocks: a shorter wait records
    # that gap as a failure of every provider.
    BLOCK_WAIT_SECONDS = 30

    # Gate-exempt metrics (WebSocket block arrival) run after the timed ones.
    # If less than this is left of the budget by then, they are skipped for
    # the round: a probe cut off while waiting for the next block would be
    # recorded as a provider failure caused by the round, not the provider.
    # Covers the block wait plus connect and subscribe; normal rounds spend
    # well under 10s on the timed metrics.
    EXEMPT_PHASE_MIN_SECONDS = BLOCK_WAIT_SECONDS + 2

    # Block lag snapshot, run between the timed and the gate-exempt phase (see
    # common/head_snapshot.py): one warm-up round, then SAMPLES readings of every
    # provider's head at once, INTERVAL seconds apart. A provider needs
    # MIN_ANSWERS answered readings to get a lag for the round. Normally takes
    # about 1.5s; MAX_SECONDS caps it, and it is skipped if less is left.
    HEAD_SNAPSHOT_SAMPLES = 3
    HEAD_SNAPSHOT_INTERVAL = 0.5
    HEAD_SNAPSHOT_REQUEST_TIMEOUT = 2.0
    HEAD_SNAPSHOT_MIN_ANSWERS = 2
    HEAD_SNAPSHOT_MAX_SECONDS = 6.0

    # SOLANA TX SETTINGS
    SOLANA_CONFIRMATION_LEVEL = "confirmed"
    PRIORITY_FEE_MICROLAMPORTS = 200_000
    COMPUTE_LIMIT = 1000
    # The memo tx loads 17,408 bytes: the Memo program's 17,280 bytes of data
    # plus 64 bytes per account for the program and the fee payer.
    LOADED_ACCOUNTS_DATA_SIZE_LIMIT = 32_768

    METRIC_PREFIX = "dev_" if os.getenv("VERCEL_ENV") != "production" else ""

    # Route of each Chainstack HTTP probe, for internal diagnosis only: the egress
    # IP it was sent from and that IP's location, the IP it connected to, and its
    # connect and RPC time. A separate measurement rather than labels on
    # response_latency_seconds: dashboard queries that keep every label would
    # split per IP and expose it publicly.
    ROUTE_METRIC_NAME = f"{METRIC_PREFIX}probe_route_seconds"
    # Cloudflare's trace endpoint on our own domain reports the caller's IP,
    # country (loc) and Cloudflare PoP (colo). Queried once per invocation, after
    # the measurements, so it never runs inside a timed window.
    SOURCE_TRACE_URL = "https://chainstack.com/cdn-cgi/trace"
    SOURCE_TRACE_TIMEOUT = 1.5

    # Every supported chain, with how far behind the latest block its old block is
    # picked. update_state fetches state for each chain listed here.
    BLOCK_OFFSET_RANGES: ClassVar[dict[str, tuple[int, int]]] = {
        "ethereum": (7200, 10000),
        "base": (7200, 10000),
        "solana": (432000, 648000),
        "arbitrum": (7200, 10000),
        "bnb": (7200, 10000),
        "hyperliquid": (3600, 7200),
        "robinhood": (18000, 25000),
        "arc": (7200, 14400),
    }

    # Per-chain offset for the verifier (eth_getProof at VERIFY_BLOCK).
    # Sized to fit Chainstack's empirically-measured proof-retention window
    # per chain — proofs are MPT trie nodes which prune ~128 blocks deep on
    # geth-family clients, much shallower than the snapshot-served balance
    # window that BLOCK_OFFSET_RANGES targets. Verified ranges as of 2026-05:
    #   Ethereum max retention ≈ 10,000 blocks, but Geth keeps only the
    #                            last 128 states in memory: proofs there
    #                            take ~0.1-0.3 s, older ones need state
    #                            rebuilt and can take tens of seconds.
    #                            (96, 120) is past finality (~64 blocks)
    #                            and leaves 8 blocks of head-drift margin
    #                            under the 128 edge.
    #   Base     max retention ≈   121 blocks (~4 min)
    #   BNB      max retention ≈   117 blocks (~5.8 min)
    #   Arbitrum max retention ≈   107 blocks (~27 s) — tightest; arb head
    #                            moves fast so we keep extra headroom for
    #                            in-cron drift.
    #   Robinhood max retention ≈   128 blocks but only ~12.8 s (~100 ms
    #                            blocks) — shortest wall-clock window of any
    #                            chain. Kept at (30, 70): measured round is
    #                            ~0.1 s with 1-7 block head-drift, so
    #                            effective proof depth stays ~<100, leaving
    #                            ~28 blocks of margin under the 128 prune edge
    #                            for slower/cold prod rounds.
    VERIFY_BLOCK_OFFSET_RANGES: ClassVar[dict[str, tuple[int, int]]] = {
        "ethereum": (96, 120),
        # base deferred — no historical proofs available (see verify_state.py)
        "arbitrum": (50, 70),
        "bnb": (30, 100),
        "robinhood": (30, 70),
        # arc deferred — no historical proofs available (see verify_state.py)
    }


class BlobStorageConfig:
    """Default configuration for blob storage."""

    # update_state runs for at most 59 s (maxDuration). Each chain's fetch
    # gets STATE_FETCH_DEADLINE seconds, then falls back to its previous
    # state, which leaves time to write the blob. A single RPC request or
    # blob request is capped separately.
    STATE_FETCH_DEADLINE = 35.0
    STATE_RPC_TIMEOUT = 10.0
    BLOB_REQUEST_TIMEOUT = 10.0

    BLOB_BASE_URL = "https://blob.vercel-storage.com"
    BLOB_FILENAME = "blockchain-data.json"
    FOLDER_PREFIX = "dev-" if os.getenv("VERCEL_ENV") != "production" else "prod-"
    BLOB_FOLDER = f"{FOLDER_PREFIX}rpc-dashboard"
