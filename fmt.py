"""Turn verbose Garmin JSON into compact, human-readable structures.

Everything here is pure (no network) so it can be unit-tested with saved responses.
Every tool in server.py exposes ``raw=True`` to bypass these helpers.
"""

from __future__ import annotations

import os
from datetime import UTC, date, datetime
from typing import Any, cast
from zoneinfo import ZoneInfo

USER_TZ = ZoneInfo(os.environ.get("USER_TZ", "America/New_York"))
M_PER_MI = 1609.344

# ------------------------------------------------------------------ time


def now_local() -> datetime:
    return datetime.now(USER_TZ)


def today_local() -> date:
    return now_local().date()


def gmt_ms_to_local(ms: float) -> datetime:
    """Epoch milliseconds (true UTC) -> aware datetime in the user's timezone."""
    return datetime.fromtimestamp(ms / 1000, UTC).astimezone(USER_TZ)


def shifted_ms_to_wall(ms: float) -> datetime:
    """Garmin's '...TimestampLocal' epoch values are already shifted by the UTC offset."""
    return datetime.fromtimestamp(ms / 1000, UTC).replace(tzinfo=None)


def clock(dt: datetime) -> str:
    return dt.strftime("%I:%M %p").lstrip("0")


def hm(seconds: float | None) -> str | None:
    """7h 23m"""
    if seconds is None:
        return None
    mins = round(seconds / 60)
    h, m = divmod(mins, 60)
    return f"{h}h {m:02d}m" if h else f"{m}m"


def hms(seconds: float | None) -> str | None:
    """2:26:00 or 30:53"""
    if seconds is None:
        return None
    s = round(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


# --------------------------------------------------------------- distance / pace


def miles(meters: float | None) -> float | None:
    return None if meters is None else round(meters / M_PER_MI, 2)


def kms(meters: float | None) -> float | None:
    return None if meters is None else round(meters / 1000, 2)


def dist_str(meters: float | None) -> str | None:
    if meters is None:
        return None
    return f"{meters / M_PER_MI:.2f} mi ({meters / 1000:.2f} km)"


def feet(meters: float | None) -> int | None:
    return None if meters is None else round(meters * 3.28084)


def pace_str(seconds_per_unit: float) -> str:
    s = round(seconds_per_unit)
    return f"{s // 60}:{s % 60:02d}"


def pace_mi(mps: float | None) -> str | None:
    if not mps or mps <= 0:
        return None
    return pace_str(M_PER_MI / mps) + "/mi"


def pace_km(mps: float | None) -> str | None:
    if not mps or mps <= 0:
        return None
    return pace_str(1000 / mps) + "/km"


def mph(mps: float | None) -> str | None:
    if not mps or mps <= 0:
        return None
    return f"{mps * 3600 / M_PER_MI:.1f} mph"


def human(token: str | None) -> str | None:
    """'NEGATIVE_LATE_BED_TIME' -> 'negative late bed time'; 'NONE' -> None"""
    if not token or token in ("NONE", "NO_DATA"):
        return None
    return token.replace("_", " ").lower()


# ------------------------------------------------------------------ generic


def strip_nulls[T](obj: T) -> T:
    """Drop None, {} and [] recursively, and print whole floats as ints. Returns the same kind of value."""
    return cast(T, _strip(obj))


def _strip(obj: Any) -> Any:
    if isinstance(obj, dict):
        out = {k: _strip(v) for k, v in obj.items()}
        return {k: v for k, v in out.items() if v is not None and v != {} and v != []}
    if isinstance(obj, list):
        return [_strip(v) for v in obj]
    if isinstance(obj, float):
        return int(obj) if obj.is_integer() else round(obj, 3)
    return obj


def _numbers(seq: list[Any]) -> list[float]:
    nums: list[float] = []
    for item in seq:
        v = item[-1] if isinstance(item, list) and item else item
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            nums.append(float(v))
    return nums


def shrink(obj: Any, max_list: int = 24) -> Any:
    """Null-strip and replace long series with a short statistical summary."""
    if isinstance(obj, dict):
        return strip_nulls({k: shrink(v, max_list) for k, v in obj.items()})
    if isinstance(obj, list):
        if len(obj) > max_list:
            nums = _numbers(obj)
            summary: dict[str, Any] = {
                "count": len(obj),
                "note": "long series summarised; pass raw=true for all points",
            }
            if nums:
                summary.update(min=min(nums), max=max(nums), avg=round(sum(nums) / len(nums), 1))
            return summary
        return [shrink(v, max_list) for v in obj]
    return strip_nulls(obj)


# ------------------------------------------------------------------ sleep / hrv


def compact_sleep(d: dict[str, Any] | None) -> dict[str, Any] | None:
    """One night of sleep. Returns None for nights with no recorded sleep."""
    if not d or not d.get("calendarDate") or not d.get("sleepTimeSeconds"):
        return None
    scores = d.get("sleepScores") or {}
    total = d["sleepTimeSeconds"]
    stages: dict[str, str | None] = {}
    for label, key in (("deep", "deepSleepSeconds"), ("light", "lightSleepSeconds"), ("rem", "remSleepSeconds")):
        secs = d.get(key)
        if secs is not None:
            stages[label] = f"{hm(secs)} ({round(100 * secs / total)}%)"
    if d.get("awakeSleepSeconds") is not None:
        stages["awake"] = hm(d["awakeSleepSeconds"])
    ratings = {
        label: (scores.get(key) or {}).get("qualifierKey", "").lower() or None
        for label, key in (
            ("duration", "totalDuration"),
            ("deep", "deepPercentage"),
            ("rem", "remPercentage"),
            ("stress", "stress"),
            ("restlessness", "restlessness"),
        )
    }
    out: dict[str, Any] = {
        "date": d["calendarDate"],
        "score": (scores.get("overall") or {}).get("value"),
        "score_label": ((scores.get("overall") or {}).get("qualifierKey") or "").lower() or None,
        "total": hm(total),
        "bedtime": clock(shifted_ms_to_wall(d["sleepStartTimestampLocal"]))
        if d.get("sleepStartTimestampLocal")
        else None,
        "wake": clock(shifted_ms_to_wall(d["sleepEndTimestampLocal"])) if d.get("sleepEndTimestampLocal") else None,
        "stages": stages,
        "ratings": ratings,
        "awakenings": d.get("awakeCount"),
        "avg_hr": d.get("avgHeartRate"),
        "avg_respiration": d.get("averageRespirationValue"),
        "spo2_avg": d.get("averageSpO2Value"),
        "spo2_low": d.get("lowestSpO2Value"),
        "avg_sleep_stress": d.get("avgSleepStress"),
        "nap": hm(d["napTimeSeconds"]) if d.get("napTimeSeconds") else None,
        "feedback": human(d.get("sleepScoreFeedback")),
        "insight": human(d.get("sleepScoreInsight")),
        "sleep_need_tonight": hm((d.get("nextSleepNeed") or {}).get("actual", 0) * 60)
        if (d.get("nextSleepNeed") or {}).get("actual")
        else None,
    }
    return strip_nulls(out)


def compact_sleep_range(data: Any) -> dict[str, Any]:
    items = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    nights = [n for n in (compact_sleep(i) for i in items) if n]
    return {"nights": nights}


def compact_hrv_summaries(data: dict[str, Any] | None) -> dict[str, Any]:
    days = []
    for e in (data or {}).get("hrvSummaries") or []:
        bl = e.get("baseline") or {}
        days.append(
            strip_nulls(
                {
                    "date": e.get("calendarDate"),
                    "last_night_avg_ms": e.get("lastNightAvg"),
                    "weekly_avg_ms": e.get("weeklyAvg"),
                    "status": human(e.get("status")),
                    "balanced_range_ms": f"{bl['balancedLow']}–{bl['balancedUpper']}"
                    if bl.get("balancedLow") is not None
                    else None,
                    "low_threshold_ms": bl.get("lowUpper"),
                    "last_night_5min_high_ms": e.get("lastNight5MinHigh"),
                }
            )
        )
    return {"days": days}


# ------------------------------------------------------------------ daily wellness


def _mins(ms: float | None) -> int | None:
    return None if ms is None else round(ms / 60000)


def compact_daily(entry: dict[str, Any]) -> dict[str, Any]:
    mv = entry.get("movement") or {}
    steps = mv.get("steps") or {}
    floors = mv.get("floorsAscended") or {}
    cal = entry.get("calories") or {}
    hr = entry.get("heartRate") or {}
    im = entry.get("intensityMinutes") or {}
    st = entry.get("stress") or {}
    bb = entry.get("bodyBattery") or {}
    resp = entry.get("respiration") or {}
    ox = entry.get("pulseOx") or {}
    out = {
        "date": entry.get("calendarDate"),
        "steps": steps.get("value"),
        "step_goal": steps.get("goal"),
        "distance": dist_str(steps.get("distanceInMeters")),
        "floors_climbed": floors.get("value"),
        "calories": {
            "resting": cal.get("burnedResting"),
            "active": cal.get("burnedActive"),
            "total": cal.get("burnedTotal"),
        },
        "heart_rate": {"resting": hr.get("restingValue"), "min": hr.get("minValue"), "max": hr.get("maxValue")},
        "intensity_minutes": {
            "moderate": im.get("moderate"),
            "vigorous": im.get("vigorous"),
            "weekly_goal": im.get("goal"),
        },
        "stress": {
            "avg": st.get("avgLevel"),
            "max": st.get("maxLevel"),
            "qualifier": st.get("qualifier"),
            "minutes": {
                "rest": _mins(st.get("restDurationInMillis")),
                "low": _mins(st.get("lowStressDurationInMillis")),
                "medium": _mins(st.get("mediumStressDurationInMillis")),
                "high": _mins(st.get("highStressDurationInMillis")),
            },
        },
        "body_battery": {
            "low": bb.get("minValue"),
            "high": bb.get("maxValue"),
            "latest": bb.get("latestValue"),
            "charged": bb.get("chargedValue"),
            "drained": bb.get("drainedValue"),
        },
        "respiration_avg": resp.get("avgValue"),
        "spo2": {"avg": ox.get("avgValue"), "min": ox.get("minValue")},
    }
    return strip_nulls(out)


def compact_daily_summaries(data: dict[str, Any] | None) -> dict[str, Any]:
    return {"days": [compact_daily(e) for e in (data or {}).get("data") or []]}


def compact_stress(data: dict[str, Any] | None) -> dict[str, Any]:
    v = (data or {}).get("values") or {}
    return strip_nulls(
        {
            "date": (data or {}).get("calendarDate"),
            "overall_level": v.get("overallStressLevel"),
            "minutes": {
                "rest": round((v.get("restStressDuration") or 0) / 60),
                "low": round((v.get("lowStressDuration") or 0) / 60),
                "medium": round((v.get("mediumStressDuration") or 0) / 60),
                "high": round((v.get("highStressDuration") or 0) / 60),
            },
        }
    )


def compact_steps(data: dict[str, Any] | None) -> dict[str, Any]:
    d = data or {}
    return strip_nulls(
        {
            "date": d.get("calendarDate"),
            "steps": d.get("totalSteps"),
            "goal": d.get("stepGoal"),
            "distance": dist_str(d.get("totalDistance")),
        }
    )


def compact_body_battery(data: dict[str, Any] | None) -> dict[str, Any]:
    d = data or {}
    pts = []
    for row in d.get("bodyBatteryValuesArray") or []:
        if isinstance(row, list) and len(row) >= 2 and row[1] is not None:
            pts.append((gmt_ms_to_local(row[0]), row[1]))
    if len(pts) > 24:  # keep the shape of the day without 100+ points
        step = len(pts) / 24
        pts = [pts[int(i * step)] for i in range(24)] + [pts[-1]]
    sleep_evt = next((e for e in d.get("bodyBatteryActivityEvent") or [] if e.get("eventType") == "SLEEP"), None)
    fb = d.get("bodyBatteryDynamicFeedbackEvent") or {}
    return strip_nulls(
        {
            "date": d.get("date"),
            "charged": d.get("charged"),
            "drained": d.get("drained"),
            "high": max((v for _, v in pts), default=None),
            "low": min((v for _, v in pts), default=None),
            "latest": pts[-1][1] if pts else None,
            "sleep_recharge": (sleep_evt or {}).get("bodyBatteryImpact"),
            "status": human(fb.get("bodyBatteryLevel")),
            "points": [[clock(t), v] for t, v in pts],
        }
    )


def compact_heart_rate(data: dict[str, Any] | None) -> dict[str, Any]:
    d = data or {}
    hourly: dict[int, list[float]] = {}
    for row in d.get("heartRateValues") or []:
        if isinstance(row, list) and len(row) >= 2 and row[1] is not None:
            hourly.setdefault(gmt_ms_to_local(row[0]).hour, []).append(row[1])
    return strip_nulls(
        {
            "date": d.get("calendarDate"),
            "resting": d.get("restingHeartRate"),
            "resting_7day_avg": d.get("lastSevenDaysAvgRestingHeartRate"),
            "min": d.get("minHeartRate"),
            "max": d.get("maxHeartRate"),
            "hourly_avg": {f"{h:02d}": round(sum(v) / len(v)) for h, v in sorted(hourly.items())},
        }
    )


def compact_vo2(data: Any) -> dict[str, Any]:
    """VO2 max updates in a range (the API returns one entry per day it changed)."""
    items = data if isinstance(data, list) else [data] if data else []
    entries = []
    for item in items:
        row: dict[str, Any] = {}
        for key, label in (("generic", "running"), ("cycling", "cycling")):
            e = (item or {}).get(key)
            if e:
                row["date"] = e.get("calendarDate")
                row[label] = e.get("vo2MaxPreciseValue") or e.get("vo2MaxValue")
        if row:
            entries.append(row)
    return {"entries": entries} if entries else {"note": "No VO2 max data in range"}


def compact_weight(data: dict[str, Any] | None) -> dict[str, Any]:
    rows = (data or {}).get("dailyWeightSummaries") or []
    if not rows:
        return {"measurements": [], "note": "No weight entries in this range"}
    return {"measurements": shrink(rows)}


# ------------------------------------------------------------------ activities

BEST_EFFORTS = (  # (API field, label, distance in meters)
    ("fastestSplit_1000", "1 km", 1000.0),
    ("fastestSplit_1609", "1 mi", M_PER_MI),
    ("fastestSplit_5000", "5K", 5000.0),
    ("fastestSplit_10000", "10K", 10000.0),
    ("fastestSplit_21098", "half marathon", 21097.5),
    ("fastestSplit_42195", "marathon", 42195.0),
)


def type_key(a: dict[str, Any]) -> str | None:
    t = a.get("activityType") or a.get("activityTypeDTO") or {}
    return t.get("typeKey")


def is_run(a: dict[str, Any]) -> bool:
    key = type_key(a) or ""
    return "run" in key


def _split(a: dict[str, Any], kind: str) -> dict[str, Any] | None:
    summaries: list[dict[str, Any]] = a.get("splitSummaries") or []
    return next((s for s in summaries if s.get("splitType") == kind), None)


def normalize_detail(d: dict[str, Any]) -> dict[str, Any]:
    """Reshape get_activity()'s nested response into the flat list-item shape."""
    s = dict(d.get("summaryDTO") or {})
    start = s.get("startTimeLocal")
    flat = {
        **s,
        "activityId": d.get("activityId"),
        "activityName": d.get("activityName"),
        "activityType": d.get("activityTypeDTO"),
        "eventType": d.get("eventTypeDTO"),
        "splitSummaries": d.get("splitSummaries"),
        "isPR": (d.get("metadataDTO") or {}).get("personalRecord"),
        "startTimeLocal": start.replace("T", " ")[:19] if start else None,
        "averageRunningCadenceInStepsPerMinute": s.get("averageRunCadence"),
        "avgPower": s.get("averagePower"),
        "normPower": s.get("normalizedPower"),
        "aerobicTrainingEffect": s.get("trainingEffect"),
        "anaerobicTrainingEffect": s.get("anaerobicTrainingEffect"),
    }
    return flat


def compact_activity(a: dict[str, Any], *, detail: bool = False) -> dict[str, Any]:
    key = type_key(a)
    dist = a.get("distance") if (a.get("distance") or 0) > 0 else None
    dur = a.get("duration")
    speed = a.get("averageSpeed")
    cycling = "cycl" in (key or "") or "bik" in (key or "")
    out: dict[str, Any] = {
        "id": a.get("activityId"),
        "name": a.get("activityName"),
        "type": key,
        "start": (a.get("startTimeLocal") or "")[:16] or None,
        "distance": dist_str(dist),
        "time": hms(dur),
        "pace" if not cycling else "speed": (pace_mi(speed) if not cycling else mph(speed)) if dist else None,
        "avg_hr": a.get("averageHR"),
        "max_hr": a.get("maxHR"),
        "cadence_spm": round(a["averageRunningCadenceInStepsPerMinute"])
        if a.get("averageRunningCadenceInStepsPerMinute")
        else None,
        "avg_power_w": round(a["avgPower"]) if a.get("avgPower") else None,
        "norm_power_w": round(a["normPower"]) if a.get("normPower") else None,
        "elevation_gain": f"{feet(a['elevationGain'])} ft ({round(a['elevationGain'])} m)"
        if a.get("elevationGain")
        else None,
        "calories": round(a["calories"]) if a.get("calories") else None,
    }
    el, dr = a.get("elapsedDuration"), a.get("duration")
    if el and dr and el > dr * 1.02:
        out["elapsed"] = hms(el)
    if a.get("aerobicTrainingEffect") is not None:
        out["training_effect"] = {
            "aerobic": round(a["aerobicTrainingEffect"], 1),
            "anaerobic": round(a.get("anaerobicTrainingEffect") or 0, 1),
            "label": human(a.get("trainingEffectLabel")),
        }
    if a.get("activityTrainingLoad") is not None:
        out["training_load"] = round(a["activityTrainingLoad"])
    if a.get("isPR") or a.get("pr"):
        out["pr"] = True
    ev = (a.get("eventType") or a.get("eventTypeDTO") or {}).get("typeKey")
    if ev and ev != "uncategorized":
        out["event_type"] = ev
    if a.get("differenceBodyBattery") is not None:
        out["body_battery_change"] = a["differenceBodyBattery"]

    zones = [a.get(f"hrTimeInZone_{i}") for i in range(1, 6)]
    if any(z is not None for z in zones):
        total = sum(z or 0 for z in zones) or 1
        out["hr_zones"] = {
            f"Z{i}": f"{hm(z)} ({round(100 * z / total)}%)" for i, z in enumerate(zones, 1) if z is not None
        }

    run, walk = _split(a, "RWD_RUN"), _split(a, "RWD_WALK")
    if run and walk and (walk.get("duration") or 0) >= 120:
        out["run_walk"] = {
            "running": f"{dist_str(run.get('distance'))} at {pace_mi(run.get('averageSpeed'))}",
            "walking": f"{dist_str(walk.get('distance'))} in {hm(walk.get('duration'))}",
            "walk_breaks": walk.get("noOfSplits"),
        }

    be = {label: f"{hms(a[key_])} ({pace_mi(meters / a[key_])})" for key_, label, meters in BEST_EFFORTS if a.get(key_)}
    if be:
        out["best_efforts"] = be

    if detail:
        if a.get("directWorkoutRpe") is not None:
            out["rpe"] = f"{round(a['directWorkoutRpe'] / 10)}/10"
        if a.get("directWorkoutFeel") is not None:
            out["feel_score"] = a["directWorkoutFeel"]
        if a.get("avgGradeAdjustedSpeed"):
            out["grade_adjusted_pace"] = pace_mi(a["avgGradeAdjustedSpeed"])
        if a.get("averageHR") and speed:
            out["meters_per_heartbeat"] = round(speed * 60 / a["averageHR"], 2)
    return strip_nulls(out)


def compact_activities(items: Any) -> dict[str, Any]:
    rows = items if isinstance(items, list) else []
    return {"count": len(rows), "activities": [compact_activity(a) for a in rows]}


def compact_activity_detail(d: dict[str, Any]) -> dict[str, Any]:
    return compact_activity(normalize_detail(d), detail=True)
