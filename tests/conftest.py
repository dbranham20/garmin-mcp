"""Shared test helpers. No test touches the network: Garmin is always a fake."""

import json
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Any

# Set before the server modules are imported: fmt reads USER_TZ at import time.
os.environ.setdefault("USER_TZ", "America/New_York")
os.environ["GARMIN_PERSONAL_API_KEY"] = "test"

import pytest

import client
import fit
import fmt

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
