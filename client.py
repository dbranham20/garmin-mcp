"""Thin HTTP client for the Garmin Connect Personal API (auth, GET, small TTL cache).

Error messages reach the model, so they are fixed text plus a status code: never a response body, a URL or
the text of a network exception. Location fields are removed from every JSON response.
"""

from __future__ import annotations

import base64
import json
import os
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests

import config

BASE_URL = config.api_base_url()
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"  # noqa: S105 - a URL path, not a secret
KEY_FILE = Path(config.env("GARMIN_PERSONAL_API_KEY_FILE", "~/.config/garmin/connect-personal-api-key")).expanduser()
TIMEOUT = 30
REFRESH_WINDOW = 60 * 60  # renew the 24h token when under an hour is left
CACHE_TTL = config.cache_seconds()
CACHE_MAX = 256
UNREACHABLE = "Could not reach Garmin. Try again shortly."
# Start and end coordinates and route lines can reveal where someone lives.
_LOCATION_KEY = re.compile(r"latitude|longitude|polyline|geopoint|coordinate|^(lat|lon|lng|startpoint|endpoint)$", re.I)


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
        try:
            key = KEY_FILE.read_text().strip()
        except (OSError, UnicodeError):
            raise GarminError(f"Could not read the API key file {KEY_FILE}.") from None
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


def _explain(status: int) -> str:
    return {
        401: "Garmin rejected the API key. It may be expired or deleted; create a new one in Garmin Connect settings.",
        403: "The API key isn't allowed to read this.",
        404: "Garmin has nothing for that request. Check the date or activity ID.",
        429: "Garmin's rate limit was reached. Try again later.",
    }.get(status, "Garmin returned an error. Try again later.")


def _send(method: Callable[..., requests.Response], url: str, **kwargs: Any) -> requests.Response:
    """One HTTP call with a timeout. Network exceptions quote URLs and headers, so they are replaced."""
    try:
        return method(url, timeout=TIMEOUT, **kwargs)
    except (requests.RequestException, UnicodeError):
        raise GarminError(UNREACHABLE) from None


def _bearer(force: bool = False) -> str:
    global _token, _token_exp
    with _lock:
        if not force and _token and _token_exp - time.time() > REFRESH_WINDOW:
            return _token
        resp = _send(
            _session.post,
            BASE_URL + TOKEN_PATH,
            headers={"Accept": "*/*", "Authorization": f"ApiKey {_api_key()}"},
        )
        if not resp.ok:
            raise GarminError(f"Token request failed ({resp.status_code}). {_explain(resp.status_code)}")
        _token = resp.text.strip()
        _token_exp = _jwt_exp(_token)
        return _token


def _request(path: str, params: dict[str, Any] | None, accept: str) -> requests.Response:
    for attempt in (1, 2):
        resp = _send(
            _session.get,
            BASE_URL + path,
            params=params,
            headers={"Accept": accept, "Authorization": f"Bearer {_bearer(force=attempt == 2)}"},
        )
        if resp.status_code == 401 and attempt == 1:
            continue  # token may have been revoked; retry once with a fresh one
        if not resp.ok:
            raise GarminError(f"Garmin request failed ({resp.status_code}). {_explain(resp.status_code)}")
        return resp
    raise GarminError("unreachable")


def without_location(obj: Any) -> Any:
    """A copy of a Garmin response with every coordinate and route field removed."""
    if isinstance(obj, dict):
        return {k: without_location(v) for k, v in obj.items() if not _LOCATION_KEY.search(k)}
    if isinstance(obj, list):
        return [without_location(v) for v in obj]
    return obj


def get(path: str, params: dict[str, Any] | None = None, *, cache: bool = True) -> Any:
    """GET a JSON endpoint, minus location fields. Responses are cached briefly to avoid hammering Garmin."""
    ckey = (path, tuple(sorted((params or {}).items())))
    now = time.time()
    if cache and CACHE_TTL > 0:
        with _cache_lock:
            hit = _cache.get(ckey)
            if hit and now - hit[0] < CACHE_TTL:
                return hit[1]
    resp = _request(path, params, "application/json")
    try:
        data = without_location(resp.json()) if resp.content else None
    except ValueError:
        raise GarminError("Garmin returned something that isn't JSON.") from None
    if cache and CACHE_TTL > 0:
        with _cache_lock:
            if len(_cache) >= CACHE_MAX:
                _cache.pop(min(_cache, key=lambda k: _cache[k][0]), None)
            _cache[ckey] = (now, data)
    return data


def get_bytes(path: str) -> bytes:
    """GET a binary endpoint (e.g. activity FIT download). Not cached."""
    return _request(path, None, "*/*").content
