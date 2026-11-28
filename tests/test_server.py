"""End-to-end tests of the tool layer against a fake Garmin backend (no network)."""

import pytest

import client
import server
from conftest import FakeGarmin, acts

pytestmark = pytest.mark.usefixtures("fake")


def test_all_tools_return_single_dicts() -> None:
    import asyncio

    tools = asyncio.run(server.mcp.list_tools())
    assert {t.name for t in tools} >= {
        "morning_readiness",
        "race_debrief",
        "get_training_load",
        "get_activity_laps",
        "get_activity_splits",
    }


def test_compact_vs_raw_toggle() -> None:
    compact = server.get_sleep("2025-04-13")
    assert compact["score"] == 82 and "sleepScores" not in compact
    assert server.get_sleep("2025-04-13", raw=True)["sleepScores"]["overall"]["value"] == 82


def test_range_tools() -> None:
    assert [n["date"] for n in server.get_sleep_summaries("2025-04-11", "2025-04-16")["nights"]] == [
        "2025-04-13",
        "2025-04-15",
    ]
    assert server.get_stress("2025-04-11", "2025-04-16")["days"][0]["minutes"]["low"] == 200
    assert server.get_vo2_max("2025-03-23", "2025-04-16")["entries"][0]["running"] == 44.3
    assert server.get_body_battery("2025-04-15", "2025-04-15")["days"][0]["latest"] == 40
    assert "No weight" in server.get_weight("2025-03-23", "2025-04-16")["note"]
    assert server.get_daily_summaries("2025-04-15", "2025-04-15")["days"][0]["steps"] == 6000
    assert server.get_profile()["series"]["count"] == 100  # generic shrink of long series


def test_bad_dates_rejected() -> None:
    with pytest.raises(client.GarminError):
        server.get_sleep("yesterday")
    with pytest.raises(client.GarminError):
        server.get_steps("2025-04-16", "2025-03-23")
    with pytest.raises(client.GarminError):
        server.get_steps("2020-01-01", "2025-03-23")


def test_search_and_activity() -> None:
    r = server.search_activities(limit=3)
    assert r["count"] == len(acts()) and r["activities"][0]["name"]
    a = server.get_activity(1)
    assert a["rpe"] == "8/10" and a["distance"].startswith("13.16")


def test_laps_and_splits_from_fit(fake: FakeGarmin) -> None:
    laps = server.get_activity_laps(1)
    assert laps["lap_count"] == 4
    s = server.get_activity_splits(1, "km")
    assert s["unit"] == "km" and s["halves"]["split_type"]
    with pytest.raises(client.GarminError):
        server.get_activity_splits(1, "furlong")


def test_training_load() -> None:
    out = server.get_training_load(days=7, weeks=4)
    assert out["summary"]["as_of"] == "2025-04-16" and len(out["recent_days"]) == 7 and len(out["weeks"]) == 4
    assert out["summary"]["fitness_ctl"] > 0


def test_morning_readiness() -> None:
    out = server.morning_readiness()
    assert out["verdict"] in {"good to go", "normal", "take it easier", "prioritise recovery"}
    assert out["sleep"]["date"] == "2025-04-15" and "No sleep recorded yet for 2025-04-16" in out["sleep_note"]
    assert any(s["factor"] == "HRV status" for s in out["signals"]) and out["training"]["fitness_ctl"] > 0


def test_race_debrief_auto_picks_race_and_compares() -> None:
    out = server.race_debrief()
    assert out["race"]["id"] == 1000000001 and out["race"]["pr"] is True
    assert out["compared_with"]["recent_similar_efforts"][0]["name"] == "Spring half"
    assert out["pacing"]["halves"]["split_type"] and out["pacing"]["mile_splits"]
    assert "build_up" in out


def test_race_debrief_degrades_without_fit(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(path: str) -> bytes:
        raise client.GarminError("no file")

    monkeypatch.setattr(client, "get_bytes", boom)
    out = server.race_debrief(activity_id=1000000001)
    assert "unavailable" in out["pacing"] and "compared_with" in out


def test_recent_overview() -> None:
    out = server.recent_overview(7)
    assert out["start"] == "2025-04-10" and out["end"] == "2025-04-16"
    assert out["sleep"]["nights"] and out["hrv"]["days"] and out["daily"]["days"] and out["activities"]["count"]


def test_today_tool_uses_user_timezone() -> None:
    assert server.today()["timezone"] == "America/New_York"
