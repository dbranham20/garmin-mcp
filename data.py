"""Fetch helpers that combine several Garmin endpoints (all HTTP goes through client.py)."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import client

PAGE = 100


def activities(start: date, end: date, activity_type: str | None = None, max_pages: int = 8) -> list[dict[str, Any]]:
    """All activities in [start, end], newest first. Pages through the search endpoint."""
    out: list[dict[str, Any]] = []
    for page in range(max_pages):
        params: dict[str, Any] = {
            "start": page * PAGE,
            "limit": PAGE,
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
        }
        if activity_type:
            params["activityType"] = activity_type
        batch = client.get("/activitylist-service/activities/search/activities", params) or []
        out.extend(batch)
        if len(batch) < PAGE:
            break
    return out


def sleep_range(start: date, end: date) -> Any:
    return client.get(
        "/sleep-service/sleep/dailySleepSummariesByDate", {"startDate": start.isoformat(), "endDate": end.isoformat()}
    )


def hrv_range(start: date, end: date) -> Any:
    return client.get(f"/hrv-service/hrv/daily/{start.isoformat()}/{end.isoformat()}")


def daily_range(start: date, end: date) -> Any:
    return client.get(
        "/usersummary-service/v2/dailysummaries", {"startDate": start.isoformat(), "endDate": end.isoformat()}
    )


def heart_rate(day: date) -> Any:
    return client.get("/wellness-service/wellness/dailyHeartRate", {"date": day.isoformat()})


def activity_detail(activity_id: int) -> Any:
    return client.get(f"/activity-service/activity/{int(activity_id)}")


def days_ago(n: int, today: date) -> date:
    return today - timedelta(days=n)
