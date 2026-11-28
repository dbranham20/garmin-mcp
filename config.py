"""Settings from environment variables. An empty variable counts as unset.

A mistyped optional setting falls back to its default with a warning instead of stopping the server.
Messages name the variable but never repeat its value, which could be a misplaced secret.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_BASE_URL = "https://personal.connectapi.garmin.com"
DEFAULT_CACHE_SECONDS = 300
DEFAULT_TZ = "America/New_York"
DEFAULT_PORT = 8000
DEFAULT_NAME = "garmin-personal"
# 32+ URL-safe characters is ~190 bits of entropy: not guessable, so no attempt limit is needed.
SECRET_PATTERN = re.compile(r"[A-Za-z0-9_-]{32,}")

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


@dataclass(frozen=True)
class Config:
    """What the HTTP server needs for Claude to sign in. Garmin's own settings are read by client.py."""

    name: str
    domain: str
    setup_secret: str

    def sign_in_problems(self) -> list[str]:
        """Why Claude can't connect yet. While this is non-empty, the MCP endpoint is not served at all."""
        problems = []
        if not self.domain:
            problems.append("MCP_DOMAIN or RAILWAY_PUBLIC_DOMAIN is not set")
        if not SECRET_PATTERN.fullmatch(self.setup_secret):
            problems.append("SETUP_SECRET must be at least 32 characters of A-Z a-z 0-9 _ -")
        return problems


def load() -> Config:
    return Config(name=env("MCP_NAME", DEFAULT_NAME), domain=public_domain(), setup_secret=env("SETUP_SECRET"))
