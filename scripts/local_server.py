"""Serve one function locally at http://localhost:8000.

Loads ``.env.local`` and ``endpoints.json``, then runs the entry point's own
handler, so a request does what the cron would do: ``api/write/solana.py``
sends real transactions, and results go to Grafana or blob storage if their
settings are in ``.env.local``.

Usage:
    uv run python scripts/local_server.py api/read/arbitrum.py
"""

import importlib
import json
import os
import sys
from http.server import HTTPServer
from pathlib import Path

import dotenv

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))


def main() -> None:
    """Serve the entry point given on the command line."""
    if len(sys.argv) != 2 or not (REPO / sys.argv[1]).is_file():
        sys.exit("Usage: uv run python scripts/local_server.py api/<group>/<name>.py")

    # Entry points read the environment on import, so load it first.
    dotenv.load_dotenv(REPO / ".env.local")
    os.environ["ENDPOINTS"] = json.dumps(
        json.loads((REPO / "endpoints.json").read_text())
    )
    module = importlib.import_module(".".join(Path(sys.argv[1]).with_suffix("").parts))

    server = HTTPServer(("localhost", 8000), module.handler)
    print(f"Serving {sys.argv[1]} at http://localhost:8000")
    server.serve_forever()


if __name__ == "__main__":
    main()
