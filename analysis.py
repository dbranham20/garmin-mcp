"""Pure analytics over Garmin activity/wellness data: training load, readiness, race debrief.

Training load uses Garmin's own per-activity ``activityTrainingLoad`` (an EPOC-based score), not TSS,
so absolute numbers are on Garmin's scale. ATL/CTL/TSB follow the usual exponentially-weighted
definitions (7-day and 42-day time constants).
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
from typing import Any

import fmt

ATL_DAYS = 7
CTL_DAYS = 42


# ------------------------------------------------------------------ helpers


def act_date(a: dict[str, Any]) -> date | None:
    s = a.get("startTimeLocal")
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("T", " ")[:19]).date()
    except ValueError:
        return None


def daily_loads(activities: list[dict[str, Any]]) -> dict[date, float]:
    out: dict[date, float] = {}
    for a in activities:
        d, load = act_date(a), a.get("activityTrainingLoad")
        if d and load:
            out[d] = out.get(d, 0.0) + float(load)
    return out


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


# ------------------------------------------------------------------ training load


def load_series(daily: dict[date, float], start: date, end: date) -> list[dict[str, Any]]:
    """Day-by-day ATL / CTL / TSB from `start` to `end` inclusive (zero-initialised)."""
    a_atl = 1 - math.exp(-1 / ATL_DAYS)
    a_ctl = 1 - math.exp(-1 / CTL_DAYS)
    atl = ctl = 0.0
    rows = []
    d = start
    while d <= end:
        load = daily.get(d, 0.0)
        atl += (load - atl) * a_atl
        ctl += (load - ctl) * a_ctl
        rows.append({"date": d, "load": load, "atl": atl, "ctl": ctl, "tsb": ctl - atl})
        d += timedelta(days=1)
    return rows


def acwr_label(ratio: float | None) -> str | None:
    if ratio is None:
        return None
    if ratio < 0.8:
        return "low (detraining risk)"
    if ratio <= 1.3:
        return "sweet spot"
    if ratio <= 1.5:
        return "high (watch fatigue)"
    return "very high (elevated overload risk)"


def tsb_label(tsb: float) -> str:
    if tsb > 15:
        return "fresh / possibly detrained"
    if tsb >= -10:
        return "balanced"
    if tsb >= -25:
        return "productive fatigue"
    return "heavily fatigued"


def snapshot(daily: dict[date, float], end: date) -> dict[str, Any]:
    start = min(daily) if daily else end
    start = min(start, end - timedelta(days=CTL_DAYS * 2))  # warm up the exponential averages
    series = load_series(daily, start, end)
    last = series[-1]
    acute = sum(daily.get(end - timedelta(days=i), 0.0) for i in range(7))
    chronic_total = sum(daily.get(end - timedelta(days=i), 0.0) for i in range(28))
    chronic_weekly = chronic_total / 4
    ratio = acute / chronic_weekly if chronic_weekly > 0 else None
    prev_week = sum(daily.get(end - timedelta(days=i), 0.0) for i in range(7, 14))
    return {
        "as_of": end.isoformat(),
        "fitness_ctl": round(last["ctl"]),
        "fatigue_atl": round(last["atl"]),
        "form_tsb": round(last["tsb"]),
        "form_read": tsb_label(last["tsb"]),
        "load_last_7d": round(acute),
        "load_prev_7d": round(prev_week),
        "weekly_avg_last_28d": round(chronic_weekly),
        "acute_chronic_ratio": round(ratio, 2) if ratio is not None else None,
        "acute_chronic_read": acwr_label(ratio),
        "note": (
            "Garmin training-load units (EPOC-based), not TSS. "
            "Ratio bands are rough rules of thumb, not medical advice."
        ),
    }


def weekly_table(
    activities: list[dict[str, Any]], end: date, weeks: int = 8, current_label: str = " (this week)"
) -> list[dict[str, Any]]:
    first = monday(end) - timedelta(weeks=weeks - 1)
    buckets: dict[date, dict[str, Any]] = {
        first + timedelta(weeks=i): {"runs": 0, "meters": 0.0, "secs": 0.0, "load": 0.0, "longest": 0.0, "other": 0}
        for i in range(weeks)
    }
    for a in activities:
        d = act_date(a)
        if not d or monday(d) not in buckets:
            continue
        b = buckets[monday(d)]
        b["load"] += a.get("activityTrainingLoad") or 0
        if fmt.is_run(a):
            b["runs"] += 1
            b["meters"] += a.get("distance") or 0
            b["secs"] += a.get("duration") or 0
            b["longest"] = max(b["longest"], a.get("distance") or 0)
        else:
            b["other"] += 1
    rows = []
    for wk, b in buckets.items():
        rows.append(
            {
                "week_of": wk.isoformat() + (current_label if wk == monday(end) else ""),
                "runs": b["runs"],
                "run_miles": fmt.miles(b["meters"]),
                "run_time": fmt.hm(b["secs"]) if b["secs"] else None,
                "longest_run_mi": fmt.miles(b["longest"]) if b["longest"] else None,
                "other_activities": b["other"] or None,
                "load": round(b["load"]),
            }
        )
    return [fmt.strip_nulls(r) for r in rows]


def training_load_report(activities: list[dict[str, Any]], end: date, days: int = 14, weeks: int = 8) -> dict[str, Any]:
    daily = daily_loads(activities)
    snap = snapshot(daily, end)
    recent = []
    for i in range(days - 1, -1, -1):
        d = end - timedelta(days=i)
        names = []
        for a in activities:
            if act_date(a) != d:
                continue
            size = (
                (fmt.dist_str(a["distance"]) or "").split(" (")[0]
                if (a.get("distance") or 0) > 0
                else fmt.hm(a.get("duration"))
            )
            names.append(f"{a.get('activityName') or fmt.type_key(a)} ({size})")
        row: dict[str, Any] = {"date": d.isoformat(), "load": round(daily.get(d, 0))}
        if names:
            row["activities"] = names
        recent.append(row)
    first_seen = min(daily) if daily else None
    out = {"summary": snap, "weeks": weekly_table(activities, end, weeks), "recent_days": recent}
    if first_seen and (end - first_seen).days < 60:
        out["warning"] = f"Only {(end - first_seen).days} days of history found, so fitness (CTL) is still warming up."
    return out


# ------------------------------------------------------------------ readiness


def readiness(
    *,
    sleep: dict[str, Any] | None,
    hrv: dict[str, Any] | None,
    resting_hr: int | None,
    resting_hr_7d: int | None,
    body_battery_high: int | None,
    load: dict[str, Any] | None,
) -> dict[str, Any]:
    """Transparent rule-based read of recovery. Each signal adds -2..+1 to a score."""
    signals: list[dict[str, Any]] = []
    score = 0

    def add(factor: str, value: Any, read: str, pts: int) -> None:
        nonlocal score
        score += pts
        signals.append({"factor": factor, "value": value, "read": read})

    if sleep:
        sc = sleep.get("score")
        if sc is not None:
            add(
                "sleep score",
                sc,
                "good" if sc >= 85 else "fair" if sc >= 70 else "poor",
                1 if sc >= 85 else 0 if sc >= 70 else -1,
            )
        total_h = _hours(sleep.get("total"))
        if total_h is not None and total_h < 6:
            add("sleep duration", sleep["total"], "short (<6h)", -1)
        elif total_h is not None:
            add("sleep duration", sleep["total"], "adequate" if total_h < 8 else "full night", 0)
    if hrv:
        status = (hrv.get("status") or "").lower()
        pts = {"balanced": 0, "unbalanced": -1, "low": -2, "poor": -2}.get(status)
        if pts is not None:
            add("HRV status", f"{hrv.get('last_night_avg_ms')} ms (range {hrv.get('balanced_range_ms')})", status, pts)
    if resting_hr and resting_hr_7d:
        diff = resting_hr - resting_hr_7d
        add(
            "resting HR",
            f"{resting_hr} bpm ({diff:+d} vs 7-day avg)",
            "elevated" if diff >= 4 else "normal",
            -1 if diff >= 4 else 0,
        )
    if body_battery_high is not None:
        add(
            "body battery (peak)",
            body_battery_high,
            "well recharged" if body_battery_high >= 75 else "moderate" if body_battery_high >= 50 else "low",
            1 if body_battery_high >= 75 else 0 if body_battery_high >= 50 else -1,
        )
    if load:
        tsb, ratio = load.get("form_tsb"), load.get("acute_chronic_ratio")
        if tsb is not None:
            add("training form (TSB)", tsb, load.get("form_read", ""), -1 if tsb < -25 else 0)
        if ratio is not None:
            add("acute:chronic load", ratio, load.get("acute_chronic_read", ""), -1 if ratio > 1.5 else 0)

    verdict = (
        "good to go"
        if score >= 1
        else "normal"
        if score == 0
        else "take it easier"
        if score == -1
        else "prioritise recovery"
    )
    return {
        "verdict": verdict,
        "score": score,
        "signals": signals,
        "note": (
            "Simple rule-based summary of your own Garmin data, not medical advice. Trust how you feel over any score."
        ),
    }


def _hours(text: str | None) -> float | None:
    """'7h 23m' / '45m' -> hours"""
    if not text:
        return None
    h = m = 0
    for part in text.split():
        if part.endswith("h"):
            h = int(part[:-1])
        elif part.endswith("m"):
            m = int(part[:-1])
    return h + m / 60


# ------------------------------------------------------------------ race debrief


def _effort_row(a: dict[str, Any]) -> dict[str, Any]:
    speed, hr = a.get("averageSpeed"), a.get("averageHR")
    return fmt.strip_nulls(
        {
            "date": (a.get("startTimeLocal") or "")[:10],
            "name": a.get("activityName"),
            "distance": fmt.dist_str(a.get("distance")),
            "time": fmt.hms(a.get("duration")),
            "pace": fmt.pace_mi(speed),
            "avg_hr": hr,
            "meters_per_beat": round(speed * 60 / hr, 2) if speed and hr else None,
            "load": round(a["activityTrainingLoad"]) if a.get("activityTrainingLoad") else None,
            "event": (a.get("eventType") or {}).get("typeKey")
            if (a.get("eventType") or {}).get("typeKey") != "uncategorized"
            else None,
        }
    )


def comparables(
    target: dict[str, Any], history: list[dict[str, Any]], tolerance: float = 0.15, limit: int = 8
) -> list[dict[str, Any]]:
    tdist, tdate = target.get("distance") or 0, act_date(target)
    out = []
    for a in history:
        if a.get("activityId") == target.get("activityId") or not fmt.is_run(a) or not a.get("distance"):
            continue
        if "treadmill" in (fmt.type_key(a) or ""):
            continue
        d = act_date(a)
        if tdate and d and d >= tdate:
            continue
        if abs(a["distance"] - tdist) <= tolerance * tdist and a.get("averageSpeed"):
            out.append(a)
    out.sort(key=lambda a: a.get("startTimeLocal") or "", reverse=True)
    return out[:limit]


def debrief(target: dict[str, Any], history: list[dict[str, Any]], tolerance: float = 0.15) -> dict[str, Any]:
    """`target` and `history` use the flat list-item shape (see fmt.normalize_detail)."""
    comps = comparables(target, history, tolerance)
    result: dict[str, Any] = {"race": fmt.compact_activity(target, detail=True)}
    tdate = act_date(target)

    if comps:
        speeds = [a["averageSpeed"] for a in comps]
        hrs = [a["averageHR"] for a in comps if a.get("averageHR")]
        mine = target.get("averageSpeed")
        avg_speed = sum(speeds) / len(speeds)
        race_distance = (fmt.dist_str(target.get("distance")) or "").split(" (")[0]
        cmp: dict[str, Any] = {
            "similar_efforts_found": len(comps),
            "distance_window": f"±{round(tolerance * 100)}% of {race_distance}",
            "recent_similar_efforts": [_effort_row(a) for a in comps],
        }
        if mine:
            diff = (fmt.M_PER_MI / mine) - (fmt.M_PER_MI / avg_speed)
            cmp["pace_vs_their_average"] = f"{abs(round(diff))}s/mi {'slower' if diff > 0 else 'faster'}"
            cmp["rank_by_pace"] = f"{1 + sum(1 for s in speeds if s > mine)} of {len(speeds) + 1}"
        if hrs and target.get("averageHR"):
            cmp["avg_hr_vs_their_average"] = f"{round(target['averageHR'] - sum(hrs) / len(hrs)):+d} bpm"
        eff = [a["averageSpeed"] * 60 / a["averageHR"] for a in comps if a.get("averageHR")]
        if eff and mine and target.get("averageHR"):
            mine_eff = mine * 60 / target["averageHR"]
            cmp["efficiency_vs_their_average"] = (
                f"{round(100 * (mine_eff / (sum(eff) / len(eff)) - 1)):+d}% (metres per heartbeat)"
            )
        result["compared_with"] = cmp
    else:
        result["compared_with"] = {
            "similar_efforts_found": 0,
            "note": "No earlier non-treadmill runs within the distance window.",
        }

    if tdate:
        before = [a for a in history if (d := act_date(a)) and d < tdate]
        daily = daily_loads(before)
        if daily:
            eve = tdate - timedelta(days=1)
            snap = snapshot(daily, eve)
            weeks = weekly_table(before, monday(eve), 4, current_label=" (race week, before the start)")
            result["build_up"] = {
                "last_4_weeks_before_race": weeks,
                "form_the_day_before": {k: snap[k] for k in ("fitness_ctl", "fatigue_atl", "form_tsb", "form_read")},
            }
            if len(weeks) >= 2 and weeks[-1].get("run_miles") is not None:
                prior = [w.get("run_miles") or 0 for w in weeks[:-1]]
                if prior and sum(prior) / len(prior) > 0:
                    pct = round(100 * (weeks[-1].get("run_miles", 0) / (sum(prior) / len(prior)) - 1))
                    result["build_up"]["taper"] = (
                        f"mileage in race week before the start was {pct:+d}% vs the average of the 3 weeks prior"
                    )
    return result
