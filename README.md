# garmin-personal-mcp

Read-only MCP server for the official **Garmin Connect Personal API**. Runs locally (stdio) or as a
remote server (streamable HTTP) so it works from Claude on web and mobile.

## 1. Get a Garmin key
https://connect.garmin.com/app/settings/personalApiToken -> Create Key (shown once; max 1 year).

## 2. Run locally (Claude Desktop / Claude Code)
Needs Python 3.12 or newer.

    pip install -r requirements.txt
    export GARMIN_PERSONAL_API_KEY=...
    claude mcp add garmin -- python /path/to/server.py

## 3. Deploy to Railway (for mobile)
1. Push this repo to GitHub, then Railway -> New Project -> Deploy from GitHub repo.
2. Variables:
   - `GARMIN_PERSONAL_API_KEY` = your Garmin key
   - `MCP_SECRET` = output of `python -c "import secrets; print(secrets.token_urlsafe(32))"`
   - `USER_TZ` (optional) = IANA timezone, default `America/New_York`
3. Settings -> Networking -> Generate Domain, then redeploy so the server picks the domain up.
4. In Claude: Settings -> Connectors -> Add custom connector, URL:
   `https://<your-domain>/<MCP_SECRET>/mcp`

The secret path is the only access control. Treat the full URL like a password; to rotate it, change
`MCP_SECRET` and update the connector. The app does not write access logs, but Railway's HTTP logs record
request paths, so anyone with access to your Railway project can see the secret.

The server only answers requests addressed to its own domain (`RAILWAY_PUBLIC_DOMAIN`, which Railway sets).
If you connect through a custom domain, set `MCP_DOMAIN` to it. With neither set, only `/health` answers.

### All variables

| Variable | Value |
|---|---|
| `GARMIN_PERSONAL_API_KEY` | your Garmin key |
| `MCP_SECRET` | 32+ random characters; required in HTTP mode |
| `MCP_TRANSPORT` | `http` to serve over HTTP (set by `railway.json`); default stdio |
| `MCP_DOMAIN` | only for a custom domain, or when not on Railway |
| `USER_TZ` | optional IANA time zone, default `America/New_York` |
| `GARMIN_CACHE_SECONDS` | optional, default 300; 0 turns caching off |
| `GARMIN_PERSONAL_API_BASE_URL` | optional; must start with `https://` |
| `GARMIN_PERSONAL_API_KEY_FILE` | optional file to read the key from, for local use |

## Tools
Every data tool returns compact, readable JSON (hours/minutes, min/mile, nulls removed). Pass `raw=true` for
Garmin's full response. Coordinates and route lines are removed from every response, including raw ones.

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

Layout: `config.py` (settings), `client.py` (auth + HTTP + cache), `fmt.py` (compact formatting), `fit.py` (FIT parsing), `analysis.py`
(load/readiness/debrief), `data.py` (multi-endpoint fetch), `server.py` (MCP tools). The JSON in
`tests/fixtures` is made-up sample data; `sample-run.fit` comes from the MIT-licensed fitdecode test corpus
(see `THIRD_PARTY_NOTICES.md`).

## License
MIT. This project is not affiliated with or endorsed by Garmin.
