"""Run one verify_state round against live endpoints and print the result.

Runs `_verify_all` locally against the live endpoints in endpoints.json
and prints the resulting Influx lines. Does NOT push to Grafana.
"""

import asyncio
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
os.environ["ENDPOINTS"] = (REPO / "endpoints.json").read_text()
sys.path.insert(0, str(REPO))

from api.support.verify_state import _verify_all  # noqa: E402


async def main() -> None:
    """Print the lines one round would push."""
    out = await _verify_all()
    print(out)


if __name__ == "__main__":
    asyncio.run(main())
