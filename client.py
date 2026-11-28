"""Thin HTTP client for the Garmin Connect Personal API (auth, GET, small TTL cache)."""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import requests

BASE_URL = os.environ.get("GARMIN_PERSONAL_API_BASE_URL", "https://personal.connectapi.garmin.com").rstrip("/")
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"  # noqa: S105 - a URL path, not a secret
KEY_FILE = Path(
    os.environ.get("GARMIN_PERSONAL_API_KEY_FILE", "~/.config/garmin/connect-personal-api-key")
).expanduser()
TIMEOUT = 30
REFRESH_WINDOW = 60 * 60  # renew the 24h token when under an hour is left
CACHE_TTL = int(os.environ.get("GARMIN_CACHE_SECONDS", "300"))
CACHE_MAX = 256


class GarminError(RuntimeError):
    pass


_session = requests.Session()
_lock = threading.Lock()
_token: str | None = None
_token_exp = 0.0
_cache: dict[tuple[str, tuple[tuple[str, Any], ...]], tuple[float, Any]] = {}
_cache_lock = threading.Lock()


def _api_key() -> str:
    key = os.environ.get("GARMIN_PERSONAL_API_KEY", "").strip()
    if not key and KEY_FILE.is_file():
        key = KEY_FILE.read_text().strip()
    if not key:
        raise GarminError(f"No Garmin Personal API key found. Set GARMIN_PERSONAL_API_KEY or put it in {KEY_FILE}.")
    return key


def _jwt_exp(token: str) -> float:
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return float(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except (IndexError, KeyError, TypeError, ValueError):
        return time.time() + 23 * 3600  # tokens last 24h; assume slightly less


def _bearer(force: bool = False) -> str:
    global _token, _token_exp
    with _lock:
        if not force and _token and _token_exp - time.time() > REFRESH_WINDOW:
            return _token
        resp = _session.post(
            BASE_URL + TOKEN_PATH,
            headers={"Accept": "*/*", "Authorization": f"ApiKey {_api_key()}"},
            timeout=TIMEOUT,
        )
        if not resp.ok:
            raise GarminError(
                f"Token request failed ({resp.status_code}). The key may be expired or deleted; "
                "create a new one in Garmin Connect settings."
            )
        _token = resp.text.strip()
        _token_exp = _jwt_exp(_token)
        return _token


def _request(path: str, params: dict[str, Any] | None, accept: str) -> requests.Response:
    for attempt in (1, 2):
        resp = _session.get(
            BASE_URL + path,
            params=params,
            headers={"Accept": accept, "Authorization": f"Bearer {_bearer(force=attempt == 2)}"},
            timeout=TIMEOUT,
        )
        if resp.status_code == 401 and attempt == 1:
            continue  # token may have been revoked; retry once with a fresh one
        if not resp.ok:
            raise GarminError(f"GET {path} failed: {resp.status_code} {resp.text[:300]}")
        return resp
    raise GarminError("unreachable")


def get(path: str, params: dict[str, Any] | None = None, *, cache: bool = True) -> Any:
    """GET a JSON endpoint. Responses are cached briefly to avoid hammering Garmin."""
    ckey = (path, tuple(sorted((params or {}).items())))
    now = time.time()
    if cache and CACHE_TTL > 0:
        with _cache_lock:
            hit = _cache.get(ckey)
            if hit and now - hit[0] < CACHE_TTL:
                return hit[1]
    resp = _request(path, params, "application/json")
    data = resp.json() if resp.content else None
    if cache and CACHE_TTL > 0:
        with _cache_lock:
            if len(_cache) >= CACHE_MAX:
                _cache.pop(min(_cache, key=lambda k: _cache[k][0]), None)
            _cache[ckey] = (now, data)
    return data


def get_bytes(path: str) -> bytes:
    """GET a binary endpoint (e.g. activity FIT download). Not cached."""
    return _request(path, None, "*/*").content
