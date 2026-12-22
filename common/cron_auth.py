"""Authorization check shared by every cron entry point."""

import hmac
import logging
import os


def cron_request_authorized(authorization: str | None) -> bool:
    """Return True if a request may run a cron function.

    Vercel cron sends ``Authorization: Bearer <CRON_SECRET>``. ``SKIP_AUTH=true``
    turns the check off for local runs. With ``CRON_SECRET`` unset every request
    is rejected, so a missing setting can't leave an endpoint open. The compare
    takes the same time whether or not the token matches.
    """
    if os.getenv("SKIP_AUTH", "").lower() == "true":
        return True
    secret = os.getenv("CRON_SECRET", "")
    if not secret:
        logging.error("CRON_SECRET is not set; rejecting request")
        return False
    return hmac.compare_digest(
        (authorization or "").encode(), f"Bearer {secret}".encode()
    )
