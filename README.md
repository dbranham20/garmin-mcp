# garmin-personal-mcp

Read-only MCP server for the official **Garmin Connect Personal API**. Runs locally (stdio) or as a
remote server (streamable HTTP) so it works from Claude on web and mobile.

## 1. Get a Garmin key
https://connect.garmin.com/app/settings/personalApiToken -> Create Key (shown once; max 1 year).

## 2. Run locally (Claude Desktop / Claude Code)
    pip install -r requirements.txt
    export GARMIN_PERSONAL_API_KEY=...
    claude mcp add garmin -- python /path/to/server.py

## 3. Deploy to Railway (for mobile)
1. Push this repo to GitHub, then Railway -> New Project -> Deploy from GitHub repo.
2. Variables:
   - `GARMIN_PERSONAL_API_KEY` = your Garmin key
   - `MCP_SECRET` = output of `python -c "import secrets; print(secrets.token_urlsafe(32))"`
   - `USER_TZ` (optional) = IANA timezone, default `America/New_York`
3. Settings -> Networking -> Generate Domain.
4. In Claude: Settings -> Connectors -> Add custom connector, URL:
   `https://<your-domain>/<MCP_SECRET>/mcp`

The secret path is the only access control. Treat the full URL like a password; to rotate it, change
`MCP_SECRET` and update the connector. The app does not write access logs, but Railway's HTTP logs record
request paths, so anyone with access to your Railway project can see the secret.

## Tools
Every data tool returns compact, readable JSON (hours/minutes, min/mile, nulls removed). Pass `raw=true` for
Garmin's full response.

**Wellness:** get_daily_summaries, get_sleep, get_sleep_summaries, get_hrv, get_hrv_summaries, get_body_battery,
get_stress, get_steps, get_heart_rate, get_heart_rate_zones, get_vo2_max, get_spo2, get_weight, get_fitness_age, get_profile

**Activities:** search_activities, get_activity, get_activity_laps, get_activity_splits (per mile/km with a
first-half vs second-half fade check, parsed from the activity's FIT file)

**Analysis:** get_training_load (CTL/ATL/TSB, acute:chronic ratio, weekly mileage), morning_readiness
(rule-based recovery read with reasons), race_debrief (compare a race with similar past efforts, build-up/taper,
pacing), recent_overview, today

Training load uses Garmin's per-activity load (EPOC-based), not TSS, so numbers are on Garmin's scale.

## Development
    pip install -r requirements-dev.txt
    ruff check . && ruff format --check . && mypy && python -m pytest

Every pull request also runs Semgrep, a secret scan of the full history and a dependency audit. The
standards any AI assistant working here must follow are in [`CLAUDE.md`](CLAUDE.md).

Layout: `client.py` (auth + HTTP + cache), `fmt.py` (compact formatting), `fit.py` (FIT parsing), `analysis.py`
(load/readiness/debrief), `data.py` (multi-endpoint fetch), `server.py` (MCP tools). The JSON in
`tests/fixtures` is made-up sample data; `sample-run.fit` comes from the MIT-licensed fitdecode test corpus
(see `THIRD_PARTY_NOTICES.md`).

## License
MIT. This project is not affiliated with or endorsed by Garmin.
