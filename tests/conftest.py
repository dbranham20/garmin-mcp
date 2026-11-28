"""Shared test helpers. No test touches the network: Garmin is always a fake."""

import base64
import hashlib
import json
import os
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

# Set before the server modules are imported: fmt reads USER_TZ at import time.
os.environ.setdefault("USER_TZ", "America/New_York")
os.environ["GARMIN_PERSONAL_API_KEY"] = "test"

import pytest
from starlette.testclient import TestClient

import client
import config
import fit
import fmt
import oauth
import server

FX = Path(__file__).parent / "fixtures"
NOW = date(2025, 4, 16)


def load(name: str) -> Any:
    """A saved Garmin response from tests/fixtures (made-up data)."""
    return json.loads((FX / f"{name}.json").read_text())


def acts() -> list[dict[str, Any]]:
    race, tread = load("activity_race"), load("activity_treadmill")
    out = [race, tread]
    for i in range(1, 80, 2):  # easy runs every other day for context
        d = date(2025, 4, 4) - timedelta(days=i)
        out.append(
            {
                **tread,
                "activityId": 5000 + i,
                "activityName": "Easy",
                "startTimeLocal": f"{d} 07:00:00",
                "activityType": {"typeKey": "running"},
                "distance": 8000.0,
                "duration": 2800.0,
                "averageSpeed": 2.85,
                "averageHR": 148,
                "activityTrainingLoad": 70.0,
            }
        )
    # a spring half to compare with
    out.append(
        {
            **race,
            "activityId": 777,
            "activityName": "Spring half",
            "startTimeLocal": "2024-09-01 07:00:00",
            "eventType": {"typeKey": "race"},
            "averageSpeed": 2.95,
            "averageHR": 165,
            "distance": 21200.0,
            "duration": 7186.0,
            "isPR": False,
            "activityTrainingLoad": 230.0,
        }
    )
    out.sort(key=lambda a: a["startTimeLocal"], reverse=True)
    return out


class FakeGarmin:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def get(self, path: str, params: dict[str, Any] | None = None, **_: Any) -> Any:
        self.calls.append(path)
        if path.startswith("/activitylist-service"):
            return acts() if (params or {}).get("start", 0) == 0 else []
        if path.startswith("/activity-service/activity/"):
            return load("activity_detail")
        if path.startswith("/sleep-service/sleep/dailySleepSummariesByDate"):
            return [load("sleep_night"), {**load("sleep_night"), "calendarDate": "2025-04-15"}, load("sleep_empty")]
        if path.startswith("/sleep-service/sleep/dailySleep"):
            return load("sleep_night")
        if path.startswith("/hrv-service/hrv/daily"):
            return load("hrv")
        if path.startswith("/usersummary-service/v2/dailysummaries"):
            return load("daily")
        if path.startswith("/wellness-service/wellness/dailyHeartRate"):
            return load("hr")
        if path.startswith("/usersummary-service/stats/stress"):
            return [load("stress"), load("stress")]
        if path.startswith("/usersummary-service/stats/steps"):
            return [load("steps")]
        if path.startswith("/wellness-service/wellness/bodyBattery"):
            return [load("body_battery")]
        if path.startswith("/metrics-service"):
            return [load("vo2")]
        if path.startswith("/weight-service"):
            return load("weight_empty")
        return {"x": None, "series": list(range(100))}

    def get_bytes(self, path: str) -> bytes:
        return (FX / "sample-run.fit").read_bytes()


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeGarmin:
    fg = FakeGarmin()
    monkeypatch.setattr(client, "get", fg.get)
    monkeypatch.setattr(client, "get_bytes", fg.get_bytes)
    monkeypatch.setattr(fmt, "today_local", lambda: NOW)
    fit._cache.clear()
    return fg


# ---------------------------------------------------------------- the remote server

SETUP = "s" * 40
DOMAIN = "app.example.com"
BASE = f"https://{DOMAIN}"
CALLBACK = oauth.CLAUDE_CALLBACK
VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")


def make_config(**changes: Any) -> config.Config:
    values: dict[str, Any] = {"name": "test-mcp", "domain": DOMAIN, "setup_secret": SETUP}
    return config.Config(**{**values, **changes})


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Sign-in state goes to a fresh folder for every test."""
    for name in ("DATA_DIR", "RAILWAY_VOLUME_MOUNT_PATH", "RAILWAY_ENVIRONMENT_ID", "MCP_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "data"))


@pytest.fixture
def browser() -> Iterator[TestClient]:
    with TestClient(server.create_app(make_config()), base_url=BASE, follow_redirects=False) as remote:
        yield remote


# ---------------------------------------------------------------- OAuth flow helpers


def query(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def register(browser: TestClient, redirect: str = CALLBACK) -> Any:
    return browser.post(
        "/register",
        json={"client_name": "Claude", "redirect_uris": [redirect], "token_endpoint_auth_method": "none"},
    )


def authorize(browser: TestClient, client_id: str, redirect: str = CALLBACK) -> str:
    reply = browser.get(
        "/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect,
            "state": "claude-state",
            "code_challenge": CHALLENGE,
            "code_challenge_method": "S256",
            "scope": oauth.SCOPE,
        },
    )
    assert reply.status_code == 302, reply.text
    return query(reply.headers["location"])["request"]


def consent(browser: TestClient, request_id: str, code: str | None = SETUP, action: str = "allow") -> Any:
    shown = browser.get("/connect", params={"request": request_id})
    assert shown.status_code == 200
    data = {"request": request_id, "form_token": browser.cookies.get("connect_form"), "action": action}
    if code is not None:
        data["setup_code"] = code
    return browser.post("/connect", data=data)


def exchange(browser: TestClient, client_id: str, code: str, verifier: str = VERIFIER) -> Any:
    return browser.post(
        "/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "redirect_uri": CALLBACK,
            "code_verifier": verifier,
        },
    )


def refresh(browser: TestClient, client_id: str, token: str) -> Any:
    return browser.post("/token", data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": token})


def connect(browser: TestClient, code: str | None = SETUP) -> tuple[str, str]:
    """Run the whole connection as Claude would. Returns (client_id, authorization code)."""
    client_id = register(browser).json()["client_id"]
    back = consent(browser, authorize(browser, client_id), code)
    assert back.status_code == 303, back.text
    assert back.headers["location"].startswith(CALLBACK)
    returned = query(back.headers["location"])
    assert returned["state"] == "claude-state"
    return client_id, returned["code"]


def tokens(browser: TestClient) -> dict[str, Any]:
    client_id, code = connect(browser)
    issued: dict[str, Any] = exchange(browser, client_id, code).json()
    return {**issued, "client_id": client_id}


def call(browser: TestClient, token: str | None, method: str = "tools/list", params: Any = None) -> Any:
    headers = {"Accept": "application/json, text/event-stream"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return browser.post(
        "/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    )
