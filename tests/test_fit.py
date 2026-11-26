import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("USER_TZ", "America/New_York")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fit  # noqa: E402

SAMPLE = Path(__file__).parent / "fixtures" / "sample-run.fit"  # from the fitdecode test corpus (MIT)


def synth(speeds, pause_at=None, hr=150):
    """speeds: list of (meters, m/s) segments. Optional pause (60s, stationary) once distance passes pause_at."""
    t0 = datetime(2025, 4, 5, 12, 0, 0)
    recs, t, d, paused = [], 0, 0.0, False
    for meters, v in speeds:
        end = d + meters
        while d < end:
            if pause_at and not paused and d >= pause_at:
                paused = True
                t += 60  # nothing recorded for a minute
                recs.append({"timestamp": t0 + timedelta(seconds=t), "distance": d, "heart_rate": hr})
            d += v
            t += 1
            recs.append({"timestamp": t0 + timedelta(seconds=t), "distance": d, "heart_rate": hr, "cadence": 80, "enhanced_altitude": 200.0})
    return fit.Parsed(records=recs, laps=[], sport="running")


def test_even_pace_splits_ignore_pause():
    p = synth([(5000, 3.0)], pause_at=2000)
    out = fit.splits(p, "mile")
    mile_s = 1609.344 / 3.0  # 536.4s -> 8:56
    ok = ("8:55/mi", "8:56/mi", "8:57/mi")  # +-1s: the synthetic stream starts a few metres in
    assert all(s["pace"] in ok for s in out["splits"][:3]), out["splits"]  # the 60s pause did not leak into any split
    assert out["splits"][-1]["distance"].endswith("(partial)")
    assert out["halves"]["split_type"] == "even split"
    assert abs(fit.Track(p).total_s - 5000 / 3.0) < 3


def test_fade_detected():
    p = synth([(3000, 3.2), (3000, 2.6)])
    h = fit.splits(p, "km")["halves"]
    assert h["split_type"] == "positive split (faded)"
    assert h["pace_change_per_mile"].startswith("slower by")
    assert h["first_half"]["avg_hr"] == 150 and h["first_half"]["cadence_spm"] == 160  # 80 strides/min -> 160 spm


def test_no_distance_raises():
    import pytest

    p = fit.Parsed(records=[{"timestamp": datetime(2026, 1, 1)}, {"timestamp": datetime(2026, 1, 1, 0, 0, 1)}], laps=[], sport="strength_training")
    with pytest.raises(fit.FitError):
        fit.splits(p)


def test_parse_real_fit_file():
    p = fit.parse(SAMPLE.read_bytes())
    assert len(p.records) > 2000 and len(p.laps) == 4
    laps = fit.lap_table(p)
    assert laps["lap_count"] == 4 and all("time" in lap for lap in laps["laps"])
    s = fit.splits(p, "mile")
    total = fit.Track(p).total_m
    assert s["splits"] and abs(sum(1 for _ in s["splits"]) - total / 1609.344) < 1.5
    lap_dist = sum(lap["total_distance"] for lap in p.laps)
    assert abs(lap_dist - total) / total < 0.02


def test_zip_wrapper():
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("123_ACTIVITY.fit", SAMPLE.read_bytes())
    assert len(fit.parse(buf.getvalue()).laps) == 4


def test_gps_lock_altitude_spike_is_ignored():
    p = fit.parse(SAMPLE.read_bytes())
    first_mile = fit.splits(p, "mile")["splits"][0]
    ft_up = int(first_mile["climb"].split("+")[1].split(" ")[0])
    assert ft_up < 100, first_mile  # raw data has a 142 m spike in the first seconds


def test_lap_fallbacks_for_pace_and_hr():
    laps = fit.lap_table(fit.parse(SAMPLE.read_bytes()))["laps"]
    assert all("pace" in lap and "avg_hr" in lap for lap in laps), laps[0]
