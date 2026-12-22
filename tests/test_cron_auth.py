"""Self-check for cron authorization: python tests/test_cron_auth.py

Fails if any cron entry point (read/write probes, update_state, verify_state)
runs without the right ``Authorization`` header, runs when ``CRON_SECRET`` is
unset, or crashes on a header it can't compare. Runs offline: the probe
handler is a stub and the support crons stop at their region gate.
"""

import http.client
import logging
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from api.support import update_state, verify_state
from common.cron_auth import cron_request_authorized
from common.metrics_handler import BaseVercelHandler, MetricsHandler

SECRET = "s3cret-for-test"


class StubMetricsHandler:
    blockchain = "Stub"

    async def handle(self) -> tuple[str, str]:
        return "done", ""


class ProbeHandler(BaseVercelHandler):
    metrics_handler = cast(MetricsHandler, StubMetricsHandler())

    def log_message(self, *args: Any) -> None:
        pass


def quiet(cls: type[BaseHTTPRequestHandler]) -> type[BaseHTTPRequestHandler]:
    return type(cls.__name__, (cls,), {"log_message": ProbeHandler.log_message})


HANDLERS: dict[str, type[BaseHTTPRequestHandler]] = {
    "probe": ProbeHandler,
    "update_state": quiet(update_state.handler),
    "verify_state": quiet(verify_state.handler),
}


def set_env(secret: str | None, skip: str | None = None) -> None:
    # Support crons stop at the region gate; update_state needs blob settings
    # to get there. Dummy values: nothing is fetched or written.
    os.environ.pop("VERCEL_REGION", None)
    os.environ["STORE_ID"] = "test-store"
    os.environ["VERCEL_BLOB_TOKEN"] = "test-token"
    for key, value in (("CRON_SECRET", secret), ("SKIP_AUTH", skip)):
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def status(handler: type[BaseHTTPRequestHandler], header: bytes | None) -> int:
    server = HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.handle_request)
    thread.start()
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1])
    conn.putrequest("GET", "/")
    if header is not None:
        conn.putheader("Authorization", header)
    conn.endheaders()
    code = conn.getresponse().status
    conn.close()
    thread.join()
    server.server_close()
    return code


def check_helper() -> None:
    set_env(SECRET)
    assert cron_request_authorized(f"Bearer {SECRET}")
    for bad in (None, "", SECRET, f"Bearer {SECRET}x", "Bearer None", "Bearer é"):
        assert not cron_request_authorized(bad), bad

    set_env(None)
    for bad in (None, "", "Bearer None", "Bearer "):
        assert not cron_request_authorized(bad), f"unset secret accepted {bad!r}"
    set_env("")
    assert not cron_request_authorized("Bearer "), "empty secret accepted"

    set_env(None, skip="true")
    assert cron_request_authorized(None), "SKIP_AUTH=true should allow"
    set_env(None, skip="false")
    assert not cron_request_authorized(None), "SKIP_AUTH=false should not allow"


def check_handlers() -> None:
    good = f"Bearer {SECRET}".encode()
    for name, handler in HANDLERS.items():
        set_env(SECRET)
        assert status(handler, good) == 200, f"{name}: right token rejected"
        for bad in (None, b"Bearer wrong", "Bearer é".encode("latin-1")):
            assert status(handler, bad) == 401, f"{name}: {bad!r} accepted"

        set_env(None)
        for bad in (None, b"Bearer None", b"Bearer "):
            code = status(handler, bad)
            assert code == 401, f"{name}: unset CRON_SECRET, {bad!r} got {code}"


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)  # rejections log an error by design
    check_helper()
    check_handlers()
    print(f"OK: cron auth holds for the helper and {len(HANDLERS)} entry points")
