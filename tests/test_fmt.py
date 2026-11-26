import json
import os
import sys
from pathlib import Path

os.environ.setdefault("USER_TZ", "America/New_York")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fmt  # noqa: E402

FX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FX / f"{name}.json").read_text())


def test_durations_and_paces():
    assert fmt.hm(27000) == "7h 30m"
    assert fmt.hm(300) == "5m"
    assert fmt.hms(7500.19) == "2:05:00"
    assert fmt.hms(1999.99) == "33:20"
    assert fmt.pace_mi(2.824) == "9:30/mi"
    assert fmt.pace_km(2.5) == "6:40/km"
    assert fmt.pace_mi(0) is None
    assert fmt.dist_str(21180.0) == "13.16 mi (21.18 km)"
    assert fmt.human("NEGATIVE_LATE_BED_TIME") == "negative late bed time"
    assert fmt.human("NONE") is None


def test_sleep_compact():
    n = fmt.compact_sleep(load("sleep_night"))
    assert n["date"] == "2025-04-13" and n["score"] == 82 and n["total"] == "7h 30m"
    assert n["bedtime"] == "11:30 PM" and n["wake"] == "7:15 AM"
    assert n["stages"]["deep"] == "1h 30m (20%)" and n["stages"]["awake"] == "15m"
    assert n["ratings"]["rem"] == "poor" and n["nap"] == "30m"
    assert n["sleep_need_tonight"] == "8h 00m"
    assert "deepSleepSeconds" not in n


def test_sleep_range_drops_empty_nights():
    out = fmt.compact_sleep_range([load("sleep_night"), load("sleep_empty")])
    assert [x["date"] for x in out["nights"]] == ["2025-04-13"]
    assert fmt.compact_sleep(load("sleep_empty")) is None


def test_hrv():
    out = fmt.compact_hrv_summaries(load("hrv"))
    d = out["days"][1]
    assert d["status"] == "balanced" and d["balanced_range_ms"] == "44–55" and d["last_night_avg_ms"] == 50


def test_daily():
    out = fmt.compact_daily_summaries(load("daily"))["days"][0]
    assert out["steps"] == 6000 and out["heart_rate"]["resting"] == 56
    assert out["stress"]["minutes"] == {"rest": 600, "low": 200, "medium": 50, "high": 10}
    assert out["body_battery"]["latest"] == 40 and out["distance"] == "3.11 mi (5.00 km)"
    assert "hydration" not in out and "jetLag" not in out


def test_small_endpoints():
    assert fmt.compact_stress(load("stress"))["minutes"]["low"] == 200
    assert fmt.compact_steps(load("steps"))["distance"] == "3.11 mi (5.00 km)"
    assert fmt.compact_vo2(load("vo2")) == {"entries": [{"date": "2025-04-14", "running": 44.3}]}
    assert fmt.compact_vo2([load("vo2"), load("vo2")])["entries"][1]["running"] == 44.3
    assert "No weight" in fmt.compact_weight(load("weight_empty"))["note"]


def test_body_battery_and_hr():
    bb = fmt.compact_body_battery(load("body_battery"))
    assert bb["high"] == 85 and bb["low"] == 30 and bb["latest"] == 40 and bb["sleep_recharge"] == 55
    assert bb["status"] == "high" and len(bb["points"]) == 6
    hr = fmt.compact_heart_rate(load("hr"))
    assert hr["resting"] == 56 and hr["resting_7day_avg"] == 55
    assert all(len(h) == 2 for h in hr["hourly_avg"]) and "heartRateValues" not in hr


def test_activity_race():
    a = fmt.compact_activity(load("activity_race"))
    assert a["distance"] == "13.16 mi (21.18 km)" and a["time"] == "2:05:00" and a["pace"] == "9:30/mi"
    assert a["elapsed"] == "2:08:40" and a["pr"] is True
    assert a["training_load"] == 200 and a["training_effect"]["label"] == "tempo"
    assert a["hr_zones"]["Z4"].endswith("(60%)")
    assert a["best_efforts"]["5K"].startswith("28:30") and a["best_efforts"]["half marathon"].startswith("2:04:30")
    assert "run_walk" in a and a["run_walk"]["walk_breaks"] == 9
    assert a["elevation_gain"] == "492 ft (150 m)"


def test_activity_treadmill_has_no_elevation():
    a = fmt.compact_activity(load("activity_treadmill"))
    assert a["type"] == "treadmill_running" and "elevation_gain" not in a and "pr" not in a
    assert a["run_walk"]["walk_breaks"] == 6


def test_activity_detail():
    a = fmt.compact_activity_detail(load("activity_detail"))
    assert a["start"] == "2025-04-05 08:00" and a["rpe"] == "8/10" and a["pr"] is True
    assert a["grade_adjusted_pace"] == "9:25/mi" and a["meters_per_heartbeat"] == 1.09


def test_shrink_long_series():
    big = {"x": [[i, i % 7] for i in range(100)], "keep": [1, 2], "none": None}
    out = fmt.shrink(big)
    assert out["x"]["count"] == 100 and out["x"]["max"] == 6.0 and out["keep"] == [1, 2] and "none" not in out


def test_today_local_uses_user_tz():
    assert fmt.today_local() == fmt.now_local().date()
    assert str(fmt.USER_TZ) == "America/New_York"
