"""Parse Garmin activity FIT files into laps, per-mile/km splits and a first-half/second-half comparison."""

from __future__ import annotations

import io
import threading
import zipfile
import zlib
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import fitdecode

import fmt

PAUSE_GAP_S = 30  # a gap this long with (almost) no movement counts as a pause
MIN_SPLIT_FRACTION = 0.05  # drop trailing slivers shorter than this fraction of a split
ASCENT_HYSTERESIS_M = 1.0


class FitError(RuntimeError):
    pass


def extract_fit(blob: bytes) -> bytes:
    """Garmin's download endpoint returns a ZIP containing the .fit file; accept either form."""
    if blob[:2] != b"PK":
        return blob
    try:
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".fit")]
            content = z.read(names[0]) if names else None
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError):
        raise FitError("Could not open the downloaded ZIP file") from None
    if content is None:
        raise FitError("ZIP contained no .fit file")
    return content


@dataclass
class Parsed:
    records: list[dict[str, Any]]
    laps: list[dict[str, Any]]
    sport: str | None


def parse(blob: bytes) -> Parsed:
    data = extract_fit(blob)
    records: list[dict[str, Any]] = []
    laps: list[dict[str, Any]] = []
    sport: str | None = None
    try:
        with fitdecode.FitReader(io.BytesIO(data), check_crc=fitdecode.CrcCheck.WARN) as reader:
            for frame in reader:
                if frame.frame_type != fitdecode.FIT_FRAME_DATA:
                    continue
                if frame.name == "record":
                    records.append({f.name: f.value for f in frame.fields if f.value is not None})
                elif frame.name == "lap":
                    laps.append({f.name: f.value for f in frame.fields if f.value is not None})
                elif frame.name == "session" and frame.has_field("sport"):
                    sport = str(frame.get_value("sport"))
    except Exception as exc:  # corrupt/truncated file; the parser's message can quote file contents
        raise FitError("Could not parse FIT file") from exc
    records = [r for r in records if isinstance(r.get("timestamp"), datetime)]
    records.sort(key=lambda r: r["timestamp"])
    return Parsed(records=records, laps=laps, sport=sport)


def _spm(cadence: float | None, fractional: float | None, sport: str | None) -> float | None:
    """FIT run cadence is strides/min for one foot; convert to steps/min. Cycling cadence is rpm."""
    if cadence is None:
        return None
    if (sport and "run" in sport) or sport in (None, "walking", "hiking"):
        return 2 * (cadence + (fractional or 0))
    return float(cadence)


def _median_filter(values: list[float | None], window: int = 21) -> list[float | None]:
    """Rolling median; removes the altitude spikes watches report while GPS is still locking on."""
    half = window // 2
    out: list[float | None] = []
    for i, v in enumerate(values):
        if v is None:
            out.append(None)
            continue
        neigh = sorted(x for x in values[max(0, i - half) : i + half + 1] if x is not None)
        out.append(neigh[len(neigh) // 2])
    return out


class Track:
    """Distance-indexed view of the record stream with pauses removed from elapsed time."""

    def __init__(self, parsed: Parsed):
        recs = [r for r in parsed.records if r.get("distance") is not None]
        if len(recs) < 2:
            raise FitError("FIT file has no distance data (indoor/strength activity?)")
        t0 = recs[0]["timestamp"]
        self.t: list[float] = []
        self.d: list[float] = []
        self.adj: list[float] = []
        self.hr: list[float | None] = []
        self.pw: list[float | None] = []
        self.cad: list[float | None] = []
        self.alt: list[float | None] = []
        paused = 0.0
        last_d = 0.0
        for r in recs:
            t = (r["timestamp"] - t0).total_seconds()
            d = max(float(r["distance"]), last_d)  # distance never goes backwards
            if self.t:
                gap, dd = t - self.t[-1], d - self.d[-1]
                if gap > PAUSE_GAP_S and dd < 0.5 * gap:
                    paused += gap
            last_d = d
            self.t.append(t)
            self.d.append(d)
            self.adj.append(t - paused)
            self.hr.append(r.get("heart_rate"))
            self.pw.append(r.get("power"))
            self.cad.append(_spm(r.get("cadence"), r.get("fractional_cadence"), parsed.sport))
            self.alt.append(r.get("enhanced_altitude", r.get("altitude")))
        self.alt = _median_filter(self.alt)
        self.total_m = self.d[-1]
        self.total_s = self.adj[-1]

    def time_at(self, dist: float) -> float:
        """Moving seconds elapsed when the athlete reached `dist` meters (linear interpolation)."""
        dist = min(max(dist, 0.0), self.total_m)
        i = bisect_left(self.d, dist)
        if i == 0:
            return self.adj[0]
        d0, d1 = self.d[i - 1], self.d[i]
        if d1 == d0:
            return self.adj[i]
        frac = (dist - d0) / (d1 - d0)
        return self.adj[i - 1] + frac * (self.adj[i] - self.adj[i - 1])

    def segment(self, d0: float, d1: float) -> dict[str, Any]:
        lo, hi = bisect_left(self.d, d0), bisect_right(self.d, d1)
        idx = range(lo, max(hi, lo + 1) if lo < len(self.d) else lo)

        def mean(arr: list[Any]) -> float | None:
            vals = [arr[i] for i in idx if arr[i] is not None]
            return sum(vals) / len(vals) if vals else None

        ascent = descent = 0.0
        ref = None
        for i in idx:
            a = self.alt[i]
            if a is None:
                continue
            if ref is None:
                ref = a
            elif a - ref >= ASCENT_HYSTERESIS_M:
                ascent += a - ref
                ref = a
            elif ref - a >= ASCENT_HYSTERESIS_M:
                descent += ref - a
                ref = a
        seconds = self.time_at(d1) - self.time_at(d0)
        meters = min(d1, self.total_m) - d0
        return {
            "meters": meters,
            "seconds": seconds,
            "speed": meters / seconds if seconds > 0 else None,
            "hr": mean(self.hr),
            "power": mean(self.pw),
            "cadence": mean(self.cad),
            "ascent_m": ascent,
            "descent_m": descent,
        }


Pace = Callable[[float | None], str | None]


def _fmt_segment(seg: dict[str, Any], unit_label: str, to_pace: Pace) -> dict[str, Any]:
    return fmt.strip_nulls(
        {
            "time": fmt.hms(seg["seconds"]),
            "pace": to_pace(seg["speed"]),
            "avg_hr": round(seg["hr"]) if seg["hr"] else None,
            "avg_power_w": round(seg["power"]) if seg["power"] else None,
            "cadence_spm": round(seg["cadence"]) if seg["cadence"] else None,
            "climb": f"+{fmt.feet(seg['ascent_m'])} / -{fmt.feet(seg['descent_m'])} ft"
            if (seg["ascent_m"] or seg["descent_m"])
            else None,
        }
    )


def splits(parsed: Parsed, unit: str = "mile") -> dict[str, Any]:
    track = Track(parsed)
    unit_m = fmt.M_PER_MI if unit == "mile" else 1000.0
    label, to_pace = ("mi", fmt.pace_mi) if unit == "mile" else ("km", fmt.pace_km)
    rows = []
    k = 0
    while k * unit_m < track.total_m:
        d0, d1 = k * unit_m, min((k + 1) * unit_m, track.total_m)
        if d1 - d0 < unit_m * MIN_SPLIT_FRACTION:
            break
        seg = track.segment(d0, d1)
        row = {"split": k + 1, **_fmt_segment(seg, label, to_pace)}
        if d1 - d0 < unit_m * 0.97:
            row["distance"] = f"{(d1 - d0) / unit_m:.2f} {label} (partial)"
        rows.append(row)
        k += 1
    return {
        "unit": label,
        "total_distance": fmt.dist_str(track.total_m),
        "moving_time": fmt.hms(track.total_s),
        "splits": rows,
        "halves": halves(track, to_pace),
        "note": "Times exclude auto-pauses; walk breaks in run/walk intervals are included in pace.",
    }


def halves(track: Track, to_pace: Pace) -> dict[str, Any]:
    mid = track.total_m / 2
    a, b = track.segment(0, mid), track.segment(mid, track.total_m)
    out: dict[str, Any] = {"first_half": _fmt_segment(a, "", to_pace), "second_half": _fmt_segment(b, "", to_pace)}
    if a["speed"] and b["speed"]:
        diff = (1609.344 / b["speed"]) - (1609.344 / a["speed"])  # sec/mi, +ve = slower
        out["pace_change_per_mile"] = f"{'slower' if diff > 0 else 'faster'} by {abs(round(diff))}s"
        out["split_type"] = "positive split (faded)" if diff > 5 else "negative split" if diff < -5 else "even split"
    if a["hr"] and b["hr"]:
        out["hr_change_bpm"] = round(b["hr"] - a["hr"])
    return out


def _lap_hr(parsed: Parsed, lap: dict[str, Any]) -> tuple[int | None, int | None]:
    start, end = lap.get("start_time"), lap.get("timestamp")
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        return None, None
    hrs = [r["heart_rate"] for r in parsed.records if r.get("heart_rate") and start <= r["timestamp"] <= end]
    return (round(sum(hrs) / len(hrs)), max(hrs)) if hrs else (None, None)


def lap_table(parsed: Parsed) -> dict[str, Any]:
    sport = parsed.sport
    rows = []
    for i, lap in enumerate(parsed.laps, 1):
        dist = lap.get("total_distance")
        timer = lap.get("total_timer_time")
        speed = lap.get("enhanced_avg_speed") or lap.get("avg_speed") or (dist / timer if dist and timer else None)
        avg_hr, max_hr = lap.get("avg_heart_rate"), lap.get("max_heart_rate")
        if avg_hr is None:
            avg_hr, max_hr = _lap_hr(parsed, lap)
        cyc = sport is not None and "cycl" in sport
        rows.append(
            fmt.strip_nulls(
                {
                    "lap": i,
                    "distance": fmt.dist_str(dist) if dist else None,
                    "time": fmt.hms(timer),
                    "pace" if not cyc else "speed": (fmt.mph(speed) if cyc else fmt.pace_mi(speed)) if dist else None,
                    "avg_hr": avg_hr,
                    "max_hr": max_hr,
                    "avg_power_w": lap.get("avg_power"),
                    "cadence_spm": round(_spm(lap.get("avg_cadence"), lap.get("avg_fractional_cadence"), sport) or 0)
                    if lap.get("avg_cadence")
                    else None,
                    "ascent": f"{fmt.feet(lap['total_ascent'])} ft" if lap.get("total_ascent") else None,
                    "trigger": fmt.human(str(lap.get("lap_trigger"))) if lap.get("lap_trigger") else None,
                }
            )
        )
    return {"lap_count": len(rows), "laps": rows}


# Small in-process LRU so laps + splits + debrief on one activity download the FIT once.
_cache: OrderedDict[int, Parsed] = OrderedDict()
_CACHE_MAX = 6
_cache_lock = threading.Lock()  # tools run in worker threads


def load(activity_id: int, fetch: Callable[[str], bytes]) -> Parsed:
    with _cache_lock:
        if activity_id in _cache:
            _cache.move_to_end(activity_id)
            return _cache[activity_id]
    # Download and parse outside the lock, so one slow activity doesn't hold up the others.
    parsed = parse(fetch(f"/download-service/files/activity/{int(activity_id)}"))
    with _cache_lock:
        _cache[activity_id] = parsed
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return parsed
