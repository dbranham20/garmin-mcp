"""Settings from environment variables. An empty variable counts as unset.

A mistyped optional setting falls back to its default with a warning instead of stopping the server.
Messages name the variable but never repeat its value, which could be a misplaced secret.
"""

from __future__ import annotations

import logging
import os
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_BASE_URL = "https://personal.connectapi.garmin.com"
DEFAULT_CACHE_SECONDS = 300
DEFAULT_TZ = "America/New_York"
DEFAULT_PORT = 8000

log = logging.getLogger("garmin-mcp")


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, "").strip() or default


def _whole_number(name: str, default: int) -> int:
    value = env(name)
    if re.fullmatch(r"[0-9]{1,6}", value):
        return int(value)
    if value:
        log.warning("%s must be a whole number; using %d.", name, default)
    return default


def cache_seconds() -> int:
    return _whole_number("GARMIN_CACHE_SECONDS", DEFAULT_CACHE_SECONDS)


def port() -> int:
    return _whole_number("PORT", DEFAULT_PORT)


def user_tz() -> ZoneInfo:
    try:
        return ZoneInfo(env("USER_TZ", DEFAULT_TZ))
    except (ZoneInfoNotFoundError, ValueError, OSError):
        log.warning("USER_TZ is not an IANA time zone such as Europe/London; using %s.", DEFAULT_TZ)
        return ZoneInfo(DEFAULT_TZ)


def api_base_url() -> str:
    """The Garmin API address. Anything but HTTPS would send the API key unencrypted, so refuse to start."""
    url = env("GARMIN_PERSONAL_API_BASE_URL", DEFAULT_BASE_URL).rstrip("/")
    if not re.fullmatch(r"https://[^/?#@\s]+(/[^?#\s]*)?", url):
        raise SystemExit("GARMIN_PERSONAL_API_BASE_URL must be an https:// address, or left unset.")
    return url


def public_domain() -> str:
    """The host name Claude connects to. MCP_DOMAIN overrides Railway's, for custom domains."""
    value = env("MCP_DOMAIN", env("RAILWAY_PUBLIC_DOMAIN")).lower()
    # Accept a pasted URL: only the host (and port) matter.
    return (urlsplit(value).netloc if "://" in value else value).rstrip("/")
