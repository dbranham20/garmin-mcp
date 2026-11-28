from datetime import date, timedelta
from typing import Any

import analysis


def run(
    day: date,
    miles: float = 5.0,
    load: float = 60.0,
    hr: int = 150,
    speed: float = 3.0,
    name: str = "Run",
    typ: str = "running",
    event: str = "uncategorized",
    aid: int | None = None,
) -> dict[str, Any]:
    return {
        "activityId": aid or int(f"{day.toordinal()}{int(miles * 10)}"),
        "activityName": name,
        "startTimeLocal": f"{day.isoformat()} 07:00:00",
        "activityType": {"typeKey": typ},
        "eventType": {"typeKey": event},
        "distance": miles * 1609.344,
        "duration": miles * 1609.344 / speed,
        "averageSpeed": speed,
        "averageHR": hr,
        "activityTrainingLoad": load,
    }


END = date(2025, 4, 16)


def block(days: int = 100, per: int = 3, load: float = 60.0) -> list[dict[str, Any]]:
    """A steady diet: a run every `per` days for `days` days ending at END."""
    return [run(END - timedelta(days=i), load=load) for i in range(0, days, per)]


def test_steady_training_is_balanced() -> None:
    daily = analysis.daily_loads(block())
    snap = analysis.snapshot(daily, END)
    assert snap["acute_chronic_ratio"] is not None and 0.7 <= snap["acute_chronic_ratio"] <= 1.3
    assert abs(snap["form_tsb"]) < 15
    assert snap["fitness_ctl"] > 10


def test_big_week_pushes_ratio_and_fatigue() -> None:
    acts = block() + [run(END - timedelta(days=i), load=200, name="Hard") for i in range(0, 5)]
    snap = analysis.snapshot(analysis.daily_loads(acts), END)
    assert snap["acute_chronic_ratio"] > 1.5 and "very high" in snap["acute_chronic_read"]
    assert snap["form_tsb"] < -10


def test_weekly_table_counts_runs_and_miles() -> None:
    acts = [
        run(date(2025, 4, 14), miles=4),
        run(date(2025, 4, 12), miles=12.0),
        run(date(2025, 4, 10), miles=3.5, typ="treadmill_running"),
        {
            "activityId": 9,
            "startTimeLocal": "2025-04-15 06:00:00",
            "activityType": {"typeKey": "strength_training"},
            "duration": 2400,
            "activityTrainingLoad": 20,
        },
    ]
    rows = analysis.weekly_table(acts, END, weeks=2)
    this, last = rows[1], rows[0]
    assert (
        "this week" in this["week_of"]
        and this["runs"] == 1
        and this["run_miles"] == 4.0
        and this["other_activities"] == 1
    )
    assert last["runs"] == 2 and last["run_miles"] == 15.5 and last["longest_run_mi"] == 12.0


def test_training_load_report_shape() -> None:
    out = analysis.training_load_report(block(40), END, days=7, weeks=3)
    assert len(out["recent_days"]) == 7 and len(out["weeks"]) == 3 and "warning" in out
    assert out["recent_days"][-1]["date"] == END.isoformat()


def test_readiness_scoring() -> None:
    good = analysis.readiness(
        sleep={"score": 91, "total": "9h 01m"},
        hrv={"status": "balanced", "last_night_avg_ms": 50, "balanced_range_ms": "44–55"},
        resting_hr=55,
        resting_hr_7d=55,
        body_battery_high=91,
        load={"form_tsb": 0, "acute_chronic_ratio": 1.0},
    )
    assert good["verdict"] == "good to go" and good["score"] >= 1
    bad = analysis.readiness(
        sleep={"score": 60, "total": "5h 10m"},
        hrv={"status": "low", "last_night_avg_ms": 35, "balanced_range_ms": "44–55"},
        resting_hr=64,
        resting_hr_7d=55,
        body_battery_high=35,
        load={
            "form_tsb": -30,
            "form_read": "heavily fatigued",
            "acute_chronic_ratio": 1.7,
            "acute_chronic_read": "very high",
        },
    )
    assert bad["verdict"] == "prioritise recovery" and bad["score"] <= -5
    assert any(s["factor"] == "resting HR" and s["read"] == "elevated" for s in bad["signals"])
    assert (
        analysis.readiness(
            sleep=None, hrv=None, resting_hr=None, resting_hr_7d=None, body_battery_high=None, load=None
        )["verdict"]
        == "normal"
    )


def test_debrief_compares_similar_distance_only() -> None:
    race_day = date(2025, 4, 5)
    race = run(race_day, miles=13.16, speed=2.824, hr=155, load=200, name="Half", aid=1)
    hist = [
        run(
            date(2024, 9, 1), miles=13.1, speed=2.95, hr=165, name="Spring half", event="race", aid=2
        ),  # comparable, faster
        run(date(2024, 3, 30), miles=13.0, speed=2.75, hr=160, name="Old half", aid=3),  # comparable, slower
        run(date(2025, 3, 29), miles=3.0, name="short", aid=4),  # not comparable
        run(date(2025, 3, 23), miles=10.0, name="long", aid=5),  # outside 15%
        run(date(2025, 4, 1), miles=13.2, typ="treadmill_running", name="treadmill", aid=6),  # treadmill excluded
        run(date(2025, 4, 11), miles=13.1, name="after the race", aid=7),  # later than the race
    ] + [run(race_day - timedelta(days=i), load=50, aid=100 + i) for i in range(1, 40, 2)]
    out = analysis.debrief(race, hist)
    cw = out["compared_with"]
    names = [r["name"] for r in cw["recent_similar_efforts"]]
    assert names == ["Spring half", "Old half"], names
    assert cw["rank_by_pace"] == "2 of 3" and "slower" in cw["pace_vs_their_average"]
    assert cw["avg_hr_vs_their_average"].startswith("-")
    assert (
        "form_tsb" in out["build_up"]["form_the_day_before"] and len(out["build_up"]["last_4_weeks_before_race"]) == 4
    )


def test_debrief_without_history() -> None:
    out = analysis.debrief(run(date(2025, 4, 5), miles=13.1, aid=1), [])
    assert out["compared_with"]["similar_efforts_found"] == 0 and "build_up" not in out
