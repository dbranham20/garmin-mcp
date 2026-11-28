# Standards for this repository

This is a read-only MCP server for the Garmin Connect Personal API, deployed on Railway (and meant to be
published as a public Railway template) and used from Claude. It holds a Garmin API key and serves health
data (sleep, heart rate, HRV, stress, weight, activities), so **security rules here are requirements,
not suggestions.** If a request conflicts with them, stop and say so instead of working around them.

## Before you say a change is done

Run all of these and fix every failure. Don't silence a check to make it pass.

```
pip install -r requirements-dev.txt
ruff check .          # lint + Bandit security rules
ruff format --check . # formatting (run `ruff format .` to fix)
mypy                  # strict type check
python -m pytest      # tests; fails below 90% coverage
pip-audit -r requirements-dev.txt
```

CI also runs Semgrep and gitleaks. A change is done only when CI is green.

## Never

- Weaken, skip, delete or loosen a test in `tests/test_tools.py`, `tests/test_client.py` or
  `tests/test_config.py`, or lower the coverage threshold. If one fails, the code is wrong.
- Add `# noqa`, `# type: ignore`, `# nosemgrep` or `# gitleaks:allow` without a comment on the same line
  saying why it is safe. Never use them to hide a security finding.
- Add a tool or code path that changes anything in Garmin Connect: GET only, nothing written back.
- Weaken access control. Today the MCP endpoint lives at `/<MCP_SECRET>/mcp` and the server refuses to
  start in HTTP mode without a secret of 32+ URL-safe characters. Never serve tools anywhere else, never
  lower that check, and never add a route other than `/health` outside the secret path.
- Put the API key, bearer tokens, `MCP_SECRET`, full URLs with query strings, or raw response bodies in
  log lines, error messages, tool results or exceptions.
- Return GPS positions or tracks from FIT files, or add a tool whose purpose is location. Start and end
  coordinates can reveal where someone lives.
- Commit secrets, `.env` files or a real person's Garmin data. Fixtures are made up; keep them that way.
  Document new variables in `.env.example` with an empty value.
- Use `eval`, `exec`, `pickle`, `subprocess` with `shell=True`, `yaml.load` without `SafeLoader`, or
  `verify=False` on requests.
- Turn on access logs or INFO logging for uvicorn or the MCP library: request paths contain the secret.
- Remove the "not medical advice" notes from readiness, load or other health interpretations.
- Add a dependency without a reason. Prefer the standard library and what's already in `requirements.txt`.

## Always

### Tools (`server.py`)
- Write a tool as a plain function and decorate it with `@read_tool`. That registers it as `async`, marked
  `READ_ONLY`, running in a worker thread so a slow Garmin call can't stall other requests. Don't call
  `mcp.tool` directly. `tests/test_tools.py` enforces both.
- Tools run concurrently: guard any shared state with a lock.
- A docstring that tells the model what the tool returns, what each argument means and its format, and
  when to use it.
- Return compact JSON by default (`fmt.py`), with `raw=true` for Garmin's full response minus location fields.
- Validate every argument: dates through `_d`/`_range` (YYYY-MM-DD, at most 366 days), IDs as `int`, and
  page sizes and day counts clamped.

### Talking to Garmin (`client.py`, `data.py`)
- All HTTP goes through `client.py`. Every request: a timeout, HTTPS only, credentials in headers.
- Raise `GarminError` with a short, fixed explanation plus the status code. Never include the response body,
  a URL or the text of a network exception.
- JSON goes through `client.get`, which removes location fields (`without_location`). Don't bypass it.
- Cache reads (`GARMIN_CACHE_SECONDS`) so a model can't hammer Garmin's API.

### Settings
- Read every setting through `config.py` and document it in `.env.example` and the README. A mistyped
  optional setting falls back to its default with a warning; it never opens anything up.
- HTTP mode accepts requests only for the public domain (`config.public_domain`). Keep that check on.

### Tests
- Every new tool and client function gets tests: normal result, bad input, Garmin error, and a check that
  no secret appears in the output.
- Tests never touch the network. Use the fakes in `tests/conftest.py`; fixture JSON is made-up data.
- Every bug fix gets a test that would have caught it.

### Code style
- Python 3.12+, full type hints (mypy strict), small functions, plain names.
- Comments explain why, not what. Module docstrings say what the module is for.
- Keep the flat layout: one module per concern, no frameworks beyond what's here.

## Security-sensitive files

`server.py`, `client.py`, `config.py`, `data.py`, `fit.py`, `tests/test_tools.py`, `tests/test_client.py`,
`tests/test_config.py`, `tests/conftest.py`, `pyproject.toml`, `requirements*.txt`, `railway.json`, `.github/` and this file.

Change these only when the task requires it, keep the change minimal, and say in the pull request which
of them changed and why. CI flags them on every pull request so the owner reviews them by hand.
