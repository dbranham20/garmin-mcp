from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

import fit

SAMPLE = Path(__file__).parent / "fixtures" / "sample-run.fit"  # from the fitdecode test corpus (MIT)


def synth(speeds: list[tuple[float, float]], pause_at: float | None = None, hr: int = 150) -> fit.Parsed:
    """speeds: list of (meters, m/s) segments. Optional pause (60s, stationary) once distance passes pause_at."""
    t0 = datetime(2025, 4, 5, 12, 0, 0)
    recs: list[dict[str, Any]] = []
    t, d, paused = 0, 0.0, False
    for meters, v in speeds:
        end = d + meters
        while d < end:
            if pause_at and not paused and d >= pause_at:
                paused = True
                t += 60  # nothing recorded for a minute
                recs.append({"timestamp": t0 + timedelta(seconds=t), "distance": d, "heart_rate": hr})
            d += v
            t += 1
            recs.append(
                {
                    "timestamp": t0 + timedelta(seconds=t),
                    "distance": d,
                    "heart_rate": hr,
                    "cadence": 80,
                    "enhanced_altitude": 200.0,
                }
            )
    return fit.Parsed(records=recs, laps=[], sport="running")


def test_even_pace_splits_ignore_pause() -> None:
    p = synth([(5000, 3.0)], pause_at=2000)
    out = fit.splits(p, "mile")
    # 1609.344 m at 3.0 m/s is 536.4 s, so 8:56/mi
    ok = ("8:55/mi", "8:56/mi", "8:57/mi")  # +-1s: the synthetic stream starts a few metres in
    assert all(s["pace"] in ok for s in out["splits"][:3]), out["splits"]  # the 60s pause did not leak into any split
    assert out["splits"][-1]["distance"].endswith("(partial)")
    assert out["halves"]["split_type"] == "even split"
    assert abs(fit.Track(p).total_s - 5000 / 3.0) < 3


def test_fade_detected() -> None:
    p = synth([(3000, 3.2), (3000, 2.6)])
    h = fit.splits(p, "km")["halves"]
    assert h["split_type"] == "positive split (faded)"
    assert h["pace_change_per_mile"].startswith("slower by")
    assert h["first_half"]["avg_hr"] == 150 and h["first_half"]["cadence_spm"] == 160  # 80 strides/min -> 160 spm


def test_no_distance_raises() -> None:
    import pytest

    p = fit.Parsed(
        records=[{"timestamp": datetime(2026, 1, 1)}, {"timestamp": datetime(2026, 1, 1, 0, 0, 1)}],
        laps=[],
        sport="strength_training",
    )
    with pytest.raises(fit.FitError):
        fit.splits(p)


def test_parse_real_fit_file() -> None:
    p = fit.parse(SAMPLE.read_bytes())
    assert len(p.records) > 2000 and len(p.laps) == 4
    laps = fit.lap_table(p)
    assert laps["lap_count"] == 4 and all("time" in lap for lap in laps["laps"])
    s = fit.splits(p, "mile")
    total = fit.Track(p).total_m
    assert s["splits"] and abs(sum(1 for _ in s["splits"]) - total / 1609.344) < 1.5
    lap_dist = sum(lap["total_distance"] for lap in p.laps)
    assert abs(lap_dist - total) / total < 0.02


def test_zip_wrapper() -> None:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("123_ACTIVITY.fit", SAMPLE.read_bytes())
    assert len(fit.parse(buf.getvalue()).laps) == 4


def test_gps_lock_altitude_spike_is_ignored() -> None:
    p = fit.parse(SAMPLE.read_bytes())
    first_mile = fit.splits(p, "mile")["splits"][0]
    ft_up = int(first_mile["climb"].split("+")[1].split(" ")[0])
    assert ft_up < 100, first_mile  # raw data has a 142 m spike in the first seconds


def test_lap_fallbacks_for_pace_and_hr() -> None:
    laps = fit.lap_table(fit.parse(SAMPLE.read_bytes()))["laps"]
    assert all("pace" in lap and "avg_hr" in lap for lap in laps), laps[0]


@pytest.mark.parametrize(
    ("blob", "reason"),
    [
        (b"PK not really a zip", "Could not open the downloaded ZIP file"),
        (b"jane@example.com is not a FIT file", "Could not parse FIT file"),
    ],
)
def test_bad_downloads_get_a_fixed_message(blob: bytes, reason: str) -> None:
    with pytest.raises(fit.FitError) as caught:
        fit.parse(blob)
    assert str(caught.value) == reason


def test_the_cache_is_only_changed_under_its_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tools run in threads: an unguarded check-then-move can raise KeyError after an eviction."""

    class Guarded(OrderedDict[int, fit.Parsed]):
        def __contains__(self, key: object) -> bool:
            assert fit._cache_lock.locked()
            return super().__contains__(key)

        def __setitem__(self, key: int, value: fit.Parsed) -> None:
            assert fit._cache_lock.locked()
            super().__setitem__(key, value)

    def fetch(path: str) -> bytes:
        assert not fit._cache_lock.locked()  # a slow download must not hold the lock
        return SAMPLE.read_bytes()

    monkeypatch.setattr(fit, "_cache", Guarded())
    for activity_id in [*range(fit._CACHE_MAX + 2), fit._CACHE_MAX + 1]:
        fit.load(activity_id, fetch)
    assert len(fit._cache) == fit._CACHE_MAX
