# Garmin MCP

Read-only MCP server for the official **Garmin Connect Personal API**. Runs locally (stdio) or as a
remote server (streamable HTTP) so it works from Claude on web and mobile.

## 1. Get a Garmin key
https://connect.garmin.com/app/settings/personalApiToken -> Create Key (shown once; max 1 year).

## 2. Run locally (Claude Desktop / Claude Code)
Needs Python 3.12 or newer.

    pip install -r requirements.txt
    export GARMIN_PERSONAL_API_KEY=...
    claude mcp add garmin -- python /path/to/server.py

## 3. Deploy to Railway (for web and mobile)
1. Push this repo to GitHub, then Railway -> New Project -> Deploy from GitHub repo.
2. Add a **volume** with mount path `/data`. Connections are stored there; the server won't start on Railway
   without one.
3. Settings -> Networking -> Generate Domain.
4. Variables:
   - `GARMIN_PERSONAL_API_KEY` = your Garmin key
   - `SETUP_SECRET` = output of `python -c "import secrets; print(secrets.token_urlsafe(32))"`
   - `USER_TZ` (optional) = IANA timezone, default `America/New_York`
5. Redeploy, then check that `https://<your-domain>/health` returns `ok`.

## 4. Connect from Claude
1. Settings -> Connectors -> Add custom connector, URL `https://<your-domain>/mcp`.
2. Click **Connect** and enter your `SETUP_SECRET` on the page that opens.

To disconnect everything, change `SETUP_SECRET` in Railway. Every existing connection ends on the next deploy.

Until `SETUP_SECRET` and a domain are set, the server serves only `/health`. It only answers requests addressed
to its own domain (`RAILWAY_PUBLIC_DOMAIN`, which Railway sets); for a custom domain, set `MCP_DOMAIN`.

**Upgrading from the secret-URL version:** add the volume and `SETUP_SECRET`, delete `MCP_SECRET`, then
remove the old connector in Claude and add the new URL. The old URL stops working.

## Security
- Claude connects with OAuth. Every connection needs your `SETUP_SECRET`, so finding the URL isn't enough.
- Access tokens last an hour and refresh tokens rotate. Only hashes of tokens are stored.
- Only Claude's callback address and Claude Code's localhost callback can receive access.
- Requests addressed to any other host name are rejected.
- Request bodies over 64 KB are refused before they're read, except on `/mcp`, which has the MCP library's
  own 4 MB limit.
- Each client can hold at most two sign-ins in progress, so flooding from one client can't push yours out.
- No access log is written, because request paths carry one-time codes.
- Anyone with access to your Railway project can read your variables and the volume.
- The server only reads from Garmin. The sign-in code comes unchanged from
  [mcp-template-base](https://github.com/dbranham20/mcp-template-base).

## All variables

| Variable | Value |
|---|---|
| `GARMIN_PERSONAL_API_KEY` | your Garmin key |
| `SETUP_SECRET` | 32+ random characters; entered on every connection |
| `MCP_NAME` | optional, shown on the connect page |
| `MCP_TRANSPORT` | `http` to serve over HTTP (set by `railway.json`); default stdio |
| `MCP_DOMAIN` | only for a custom domain, or when not on Railway |
| `USER_TZ` | optional IANA time zone, default `America/New_York` |
| `GARMIN_CACHE_SECONDS` | optional, default 300; 0 turns caching off |
| `GARMIN_PERSONAL_API_BASE_URL` | optional; must start with `https://` |
| `GARMIN_PERSONAL_API_KEY_FILE` | optional file to read the key from, for local use |
| `DATA_DIR` | optional; where connections are stored. Railway's volume is used otherwise |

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

Run the remote server locally with `DATA_DIR=.data MCP_DOMAIN=localhost:8000 SETUP_SECRET=... MCP_TRANSPORT=http
python server.py`. Claude can only connect over HTTPS, so use Railway (or a tunnel) for end-to-end testing.

Every pull request also runs Semgrep, a secret scan of the full history and a dependency audit. The
standards any AI assistant working here must follow are in [`CLAUDE.md`](CLAUDE.md).

Layout: `auth.py` + `oauth.py` + `storage.py` (sign-in, from mcp-template-base), `config.py` (settings), `client.py` (auth + HTTP + cache), `fmt.py` (compact formatting), `fit.py` (FIT parsing), `analysis.py`
(load/readiness/debrief), `data.py` (multi-endpoint fetch), `server.py` (MCP tools). The JSON in
`tests/fixtures` is made-up sample data; `sample-run.fit` comes from the MIT-licensed fitdecode test corpus
(see `THIRD_PARTY_NOTICES.md`).

## License
MIT. This project is not affiliated with or endorsed by Garmin.
