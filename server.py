"""Read-only MCP server for the official Garmin Connect Personal API.

Auth: a Personal API key (https://connect.garmin.com/app/settings/personalApiToken) is exchanged for a
24-hour bearer token (see client.py). Nothing is ever written back to Garmin.

Every data tool returns compact, readable JSON by default; pass raw=true for Garmin's full response (location
fields are always removed). Tools are written as plain functions and registered with @read_tool, which runs
them in a worker thread so a slow Garmin call can't stall other requests.

Remote (HTTP) use needs a sign-in: Claude connects with OAuth and the owner enters SETUP_SECRET on every
connection (auth.py, oauth.py). Local (stdio) use has no sign-in.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from functools import partial, wraps
from typing import Any

import uvicorn
from anyio import to_thread
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

import analysis
import auth
import client
import config
import data
import fit
import fmt
import limits
import oauth
import storage
from client import GarminError

log = config.log
HTTP_MODE = config.env("MCP_TRANSPORT", "stdio").lower() in ("http", "streamable-http")

Result = dict[str, Any]
READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=True)
MAX_RANGE_DAYS = 366
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


_TOOLS: list[Callable[..., Awaitable[Result]]] = []


def read_tool[**P](fn: Callable[P, Result]) -> Callable[P, Result]:
    """Mark `fn` as a read-only tool that runs in a worker thread. Returns `fn` unchanged.

    Tools are collected here and added to each server by `_add_tools`, so the local (stdio) and remote (HTTP)
    servers always offer exactly the same tools.
    """

    @wraps(fn)  # the model sees fn's name, docstring and arguments
    async def run(*args: P.args, **kwargs: P.kwargs) -> Result:
        return await to_thread.run_sync(partial(fn, *args, **kwargs))

    _TOOLS.append(run)
    return fn


def _add_tools(server: FastMCP) -> FastMCP:
    for tool in _TOOLS:
        server.tool(annotations=READ_ONLY)(tool)
    return server


# ------------------------------------------------------------------ helpers


def _d(value: str) -> date:
    if not _DATE.match(value or ""):
        raise GarminError(f"Dates must be YYYY-MM-DD, got {value!r}")
    return date.fromisoformat(value)


def _range(start: str, end: str) -> tuple[date, date]:
    s, e = _d(start), _d(end)
    if e < s:
        raise GarminError("end date is before start date")
    if (e - s).days > MAX_RANGE_DAYS:
        raise GarminError(f"Range too large; keep it to {MAX_RANGE_DAYS} days or fewer.")
    return s, e


def _wrap(raw: bool, payload: Any, compact: Callable[[Any], Result]) -> Result:
    if raw:
        return payload if isinstance(payload, dict) else {"data": payload}
    return compact(payload)


def _each(fn: Callable[[Any], Result]) -> Callable[[Any], Result]:
    """Apply a per-day compactor to either one response or a list of them."""

    def run(payload: Any) -> Result:
        if isinstance(payload, list):
            return {"days": [fn(p) for p in payload]}
        return fn(payload)

    return run


# ------------------------------------------------------------------ basic tools


@read_tool
def today() -> Result:
    """Today's date and time in the user's timezone (set USER_TZ on the server; default America/New_York)."""
    n = fmt.now_local()
    return {
        "date": n.date().isoformat(),
        "weekday": n.strftime("%A"),
        "time": fmt.clock(n),
        "timezone": str(fmt.USER_TZ),
    }


@read_tool
def get_profile(raw: bool = False) -> Result:
    """User profile settings (units, birth year, etc.)."""
    return _wrap(raw, client.get("/userprofile-service/userprofile/settings"), fmt.shrink)


@read_tool
def get_daily_summaries(start_date: str, end_date: str, raw: bool = False) -> Result:
    """Daily wellness summaries for an inclusive date range (YYYY-MM-DD).

    Steps, calories, resting HR, stress, body battery and SpO2 for each day.
    """
    s, e = _range(start_date, end_date)
    return _wrap(raw, data.daily_range(s, e), fmt.compact_daily_summaries)


@read_tool
def get_sleep(day: str, raw: bool = False) -> Result:
    """Sleep for the night ending on this date: score, stages, bed/wake times, SpO2, respiration, Garmin's feedback."""
    d = _d(day)
    payload = client.get("/sleep-service/sleep/dailySleep", {"date": d.isoformat()})
    return _wrap(raw, payload, lambda p: fmt.compact_sleep(p) or {"note": f"No sleep recorded for {d}"})


@read_tool
def get_sleep_summaries(start_date: str, end_date: str, raw: bool = False) -> Result:
    """Per-night sleep summaries for an inclusive date range. Nights with no data are omitted."""
    s, e = _range(start_date, end_date)
    return _wrap(raw, data.sleep_range(s, e), fmt.compact_sleep_range)


@read_tool
def get_hrv(day: str, raw: bool = False) -> Result:
    """HRV summary for one date (overnight average, weekly average, baseline status)."""
    return _wrap(raw, client.get(f"/hrv-service/hrv/{_d(day)}"), fmt.shrink)


@read_tool
def get_hrv_summaries(start_date: str, end_date: str, raw: bool = False) -> Result:
    """Daily HRV summaries for a date range: last-night average, weekly average, balanced range and status."""
    s, e = _range(start_date, end_date)
    return _wrap(raw, data.hrv_range(s, e), fmt.compact_hrv_summaries)


@read_tool
def get_body_battery(start_date: str, end_date: str, raw: bool = False) -> Result:
    """Body Battery for a date range: charged/drained, daily high/low/latest, and the intraday curve."""
    s, e = _range(start_date, end_date)
    payload = client.get(
        "/wellness-service/wellness/bodyBattery/reports/daily", {"startDate": s.isoformat(), "endDate": e.isoformat()}
    )
    return _wrap(raw, payload, _each(fmt.compact_body_battery))


@read_tool
def get_stress(start_date: str, end_date: str, raw: bool = False) -> Result:
    """Daily stress for a date range: overall level and minutes spent resting / low / medium / high."""
    s, e = _range(start_date, end_date)
    return _wrap(raw, client.get(f"/usersummary-service/stats/stress/daily/{s}/{e}"), _each(fmt.compact_stress))


@read_tool
def get_steps(start_date: str, end_date: str, raw: bool = False) -> Result:
    """Daily steps, goal and distance for a date range."""
    s, e = _range(start_date, end_date)
    return _wrap(raw, client.get(f"/usersummary-service/stats/steps/daily/{s}/{e}"), _each(fmt.compact_steps))


@read_tool
def get_heart_rate(day: str, raw: bool = False) -> Result:
    """Heart rate for one date: resting, 7-day resting average, min/max, and hourly averages."""
    return _wrap(raw, data.heart_rate(_d(day)), fmt.compact_heart_rate)


@read_tool
def get_heart_rate_zones(raw: bool = False) -> Result:
    """Configured heart-rate zones."""
    return _wrap(raw, client.get("/biometric-service/heartRateZones/v2"), fmt.shrink)


@read_tool
def get_vo2_max(start_date: str, end_date: str, raw: bool = False) -> Result:
    """VO2 max estimates (days when the estimate changed) for a date range."""
    s, e = _range(start_date, end_date)
    return _wrap(raw, client.get(f"/metrics-service/metrics/maxmet/daily/{s}/{e}"), fmt.compact_vo2)


@read_tool
def get_spo2(day: str, raw: bool = False) -> Result:
    """Pulse-ox / SpO2 for one date."""
    return _wrap(raw, client.get(f"/wellness-service/wellness/daily/spo2acclimation/{_d(day)}"), fmt.shrink)


@read_tool
def get_weight(start_date: str, end_date: str, raw: bool = False) -> Result:
    """Weight and body-composition measurements for a date range."""
    s, e = _range(start_date, end_date)
    return _wrap(raw, client.get(f"/weight-service/weight/range/{s}/{e}", {"includeAll": "true"}), fmt.compact_weight)


@read_tool
def get_fitness_age(day: str, raw: bool = False) -> Result:
    """Fitness age for one date."""
    return _wrap(raw, client.get(f"/fitnessage-service/fitnessage/v2/{_d(day)}"), fmt.shrink)


# ------------------------------------------------------------------ activities


@read_tool
def search_activities(
    start: int = 0,
    limit: int = 20,
    start_date: str | None = None,
    end_date: str | None = None,
    activity_type: str | None = None,
    raw: bool = False,
) -> Result:
    """List activities, newest first. Page with start/limit (max 100).

    Filter by date range and activity type key (e.g. 'running').
    """
    params: dict[str, Any] = {"start": max(0, start), "limit": min(max(1, limit), 100)}
    if start_date:
        params["startDate"] = _d(start_date).isoformat()
    if end_date:
        params["endDate"] = _d(end_date).isoformat()
    if activity_type:
        params["activityType"] = activity_type
    payload = client.get("/activitylist-service/activities/search/activities", params)
    return _wrap(raw, payload, fmt.compact_activities)


@read_tool
def get_activity(activity_id: int, raw: bool = False) -> Result:
    """Summary of one activity by ID (from search_activities): pace, HR, power, effort, run/walk split, RPE."""
    return _wrap(raw, data.activity_detail(activity_id), fmt.compact_activity_detail)


@read_tool
def get_activity_laps(activity_id: int) -> Result:
    """Per-lap table for an activity (distance, time, pace, HR, power, cadence, climb), read from its FIT file."""
    parsed = fit.load(activity_id, client.get_bytes)
    return {"activity_id": activity_id, **fit.lap_table(parsed)}


@read_tool
def get_activity_splits(activity_id: int, unit: str = "mile") -> Result:
    """Per-mile (unit='mile') or per-km (unit='km') splits with pace, HR, power, cadence and climb, plus a
    first-half vs second-half comparison that shows whether you faded. Built from the activity's FIT file."""
    if unit not in ("mile", "km"):
        raise GarminError("unit must be 'mile' or 'km'")
    parsed = fit.load(activity_id, client.get_bytes)
    return {"activity_id": activity_id, **fit.splits(parsed, unit)}


# ------------------------------------------------------------------ analysis


def _load_window(today_: date, back_days: int = 150) -> list[dict[str, Any]]:
    return data.activities(today_ - timedelta(days=back_days), today_)


@read_tool
def get_training_load(days: int = 14, weeks: int = 8) -> Result:
    """Training load picture: fitness (CTL), fatigue (ATL), form (TSB), acute:chronic load ratio, weekly mileage and
    load for the last N weeks, and day-by-day load. Uses Garmin's per-activity training load."""
    days, weeks = min(max(days, 1), 60), min(max(weeks, 1), 26)
    end = fmt.today_local()
    return analysis.training_load_report(_load_window(end), end, days=days, weeks=weeks)


@read_tool
def morning_readiness(day: str | None = None) -> Result:
    """One-call recovery read for today (or a given date): last night's sleep, HRV status, resting HR vs your
    7-day average, Body Battery, and training form, with a simple rule-based verdict and the reasons behind it."""
    d = _d(day) if day else fmt.today_local()
    with ThreadPoolExecutor(max_workers=5) as ex:
        f_sleep = ex.submit(data.sleep_range, d - timedelta(days=2), d)
        f_hrv = ex.submit(data.hrv_range, d - timedelta(days=2), d)
        f_daily = ex.submit(data.daily_range, d - timedelta(days=1), d)
        f_hr = ex.submit(data.heart_rate, d)
        f_acts = ex.submit(_load_window, d)
        sleep_nights = fmt.compact_sleep_range(f_sleep.result())["nights"]
        hrv_days = [
            x for x in fmt.compact_hrv_summaries(f_hrv.result())["days"] if x.get("last_night_avg_ms") is not None
        ]
        daily_days = fmt.compact_daily_summaries(f_daily.result())["days"]
        hr = fmt.compact_heart_rate(f_hr.result())
        acts = f_acts.result()

    sleep = sleep_nights[-1] if sleep_nights else None
    hrv = hrv_days[-1] if hrv_days else None
    with_bb = [x for x in daily_days if (x.get("body_battery") or {}).get("high") is not None]
    bb_day = with_bb[-1] if with_bb else None
    resting = hr.get("resting") or next(
        (x["heart_rate"]["resting"] for x in reversed(daily_days) if (x.get("heart_rate") or {}).get("resting")), None
    )
    load = analysis.snapshot(analysis.daily_loads(acts), d)
    verdict = analysis.readiness(
        sleep=sleep,
        hrv=hrv,
        resting_hr=resting,
        resting_hr_7d=hr.get("resting_7day_avg"),
        body_battery_high=(bb_day or {}).get("body_battery", {}).get("high"),
        load=load,
    )
    out: Result = {
        "date": d.isoformat(),
        **verdict,
        "sleep": sleep,
        "hrv": hrv,
        "resting_hr": resting,
        "body_battery": (bb_day or {}).get("body_battery"),
        "training": {
            k: load[k]
            for k in (
                "fitness_ctl",
                "fatigue_atl",
                "form_tsb",
                "form_read",
                "load_last_7d",
                "acute_chronic_ratio",
                "acute_chronic_read",
            )
        },
        "yesterday_load": round(analysis.daily_loads(acts).get(d - timedelta(days=1), 0)),
    }
    if sleep and sleep["date"] != d.isoformat():
        out["sleep_note"] = f"No sleep recorded yet for {d}; using the night of {sleep['date']}."
    return fmt.strip_nulls(out)


@read_tool
def race_debrief(activity_id: int | None = None, tolerance_percent: int = 15, include_splits: bool = True) -> Result:
    """Debrief a race or long effort: headline stats, how it compares with your earlier runs of similar distance
    (pace, heart rate, efficiency, rank), the build-up and taper before it, and (from the FIT file) per-mile pacing and
    whether you faded. With no activity_id, uses your most recent race (event type 'race' or 'race' in the name)."""
    end = fmt.today_local()
    history = data.activities(end - timedelta(days=730), end)
    if activity_id is None:
        recent = [a for a in history if fmt.is_run(a) and (a.get("distance") or 0) >= 3000]
        races = [
            a
            for a in recent
            if (a.get("eventType") or {}).get("typeKey") == "race" or "race" in (a.get("activityName") or "").lower()
        ]
        if not races:
            options = [fmt.compact_activity(a) for a in recent[:8]]
            raise GarminError(f"No activity looks like a race. Pass activity_id. Recent longer runs: {options}")
        activity_id = races[0]["activityId"]  # history is newest first
    listed = next((a for a in history if a.get("activityId") == activity_id), {})
    flat = {**fmt.normalize_detail(data.activity_detail(activity_id)), **listed}
    out = analysis.debrief(flat, history, tolerance=min(max(tolerance_percent, 1), 50) / 100)
    if include_splits:
        try:
            s = fit.splits(fit.load(activity_id, client.get_bytes), "mile")
            out["pacing"] = {"halves": s["halves"], "mile_splits": s["splits"], "note": s["note"]}
        except (fit.FitError, GarminError) as exc:
            out["pacing"] = {"unavailable": str(exc)}
    return out


@read_tool
def recent_overview(days: int = 7) -> Result:
    """One-call snapshot of the last N days (max 30): daily summaries, sleep, HRV and activities, in compact form."""
    days = min(max(1, days), 30)
    end = fmt.today_local()
    start = end - timedelta(days=days - 1)
    with ThreadPoolExecutor(max_workers=4) as ex:
        fs = {
            "daily": ex.submit(data.daily_range, start, end),
            "sleep": ex.submit(data.sleep_range, start, end),
            "hrv": ex.submit(data.hrv_range, start, end),
            "activities": ex.submit(data.activities, start, end),
        }
    out: Result = {"start": start.isoformat(), "end": end.isoformat()}
    compactors = {
        "daily": fmt.compact_daily_summaries,
        "sleep": fmt.compact_sleep_range,
        "hrv": fmt.compact_hrv_summaries,
        "activities": fmt.compact_activities,
    }
    for name, fut in fs.items():
        try:
            out[name] = compactors[name](fut.result())
        except GarminError as exc:  # keep partial results if one endpoint fails
            out[name] = {"error": str(exc)}
    return out


# ------------------------------------------------------------------ servers


async def health(_: Request) -> Response:
    """For Railway's health check. Reveals nothing."""
    return PlainTextResponse("ok")


def build_mcp(cfg: config.Config, provider: oauth.Provider) -> FastMCP:
    """The remote server: every MCP request needs a token, issued only after the owner enters SETUP_SECRET."""
    remote = FastMCP(
        cfg.name,
        host="0.0.0.0",  # noqa: S104 - Railway routes traffic to the container; auth protects the endpoint
        port=config.port(),
        streamable_http_path="/mcp",
        stateless_http=True,
        log_level="WARNING",  # INFO logging can include request details
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(f"https://{cfg.domain}"),
            resource_server_url=AnyHttpUrl(f"https://{cfg.domain}/mcp"),
            required_scopes=[oauth.SCOPE],
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[oauth.SCOPE], default_scopes=[oauth.SCOPE]
            ),
            # This server only accepts tokens it issued itself, for itself.
            validate_token_resource=False,
        ),
        # Reject requests addressed to any other host name (DNS rebinding).
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[cfg.domain],
            allowed_origins=[f"https://{cfg.domain}"],
        ),
    )
    sign_in = auth.SignIn(cfg, provider)
    remote.custom_route("/health", methods=["GET"])(health)
    remote.custom_route("/connect", methods=["GET", "POST"])(sign_in.connect)
    return _add_tools(remote)


def create_app(cfg: config.Config | None = None) -> Starlette:
    cfg = cfg or config.load()
    if config.env("MCP_SECRET"):
        log.warning("MCP_SECRET is no longer used and can be deleted. Claude now signs in with SETUP_SECRET.")
    problems = cfg.sign_in_problems()
    if problems:
        # Without a domain and setup secret nobody can sign in, so the MCP endpoint is not served at all.
        log.warning("MCP endpoint disabled: %s", "; ".join(problems))
        app = Starlette(routes=[Route("/health", health)])
    else:
        provider = oauth.Provider(cfg.domain, storage.data_dir(), cfg.setup_secret)
        app = build_mcp(cfg, provider).streamable_http_app()
    app.add_middleware(limits.BodyLimit)
    return app


# The local server, for Claude Desktop and Claude Code over stdio. It has no sign-in: only programs on this
# computer can reach it. It is built on import, so its log level applies to the HTTP server as well.
mcp = _add_tools(FastMCP(config.DEFAULT_NAME, log_level="WARNING"))


if __name__ == "__main__":
    if HTTP_MODE:
        logging.basicConfig(level=logging.WARNING)
        # No access log: request paths and queries carry one-time codes.
        uvicorn.run(
            create_app(),
            host="0.0.0.0",  # noqa: S104 - see build_mcp
            port=config.port(),
            log_level="warning",
            access_log=False,
        )
    else:
        mcp.run(transport="stdio")
