"""Error descriptions that are safe to log.

aiohttp puts the full request URL in its error text, and provider URLs carry
the API key in the path or query. Only the scheme and host are kept.
"""

import re

_URL = re.compile(r"(\w+://)(?:[^/\s'\"@]*@)?([^/?#\s'\"]+)[^\s'\"]*")


def redact_urls(text: str) -> str:
    """Cut every URL in ``text`` down to its scheme and host."""
    return _URL.sub(r"\1\2", text)


def error_text(error: BaseException) -> str:
    """Return the error's type and message without URL paths or credentials."""
    return redact_urls(f"{type(error).__name__}: {error}")
