"""Rules every tool must follow, and how the server starts in HTTP mode."""

import asyncio
import importlib
import json
import time
from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient

import client
import server

READ_PREFIXES = ("get_", "search_", "morning_", "race_", "recent_", "today")


def registered_tools() -> list[Any]:
    return list(asyncio.run(server.mcp.list_tools()))


def test_every_tool_is_marked_read_only() -> None:
    for tool in registered_tools():
        hints = tool.annotations
        assert hints and hints.readOnlyHint is True and hints.destructiveHint is False, tool.name


def test_every_tool_is_async() -> None:
    """Sync tools run on the event loop and stall every other request, including /health."""
    for tool in server.mcp._tool_manager.list_tools():
        assert tool.is_async, f"{tool.name} must be registered with @read_tool"


def test_slow_garmin_calls_do_not_block_each_other(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow(*_: Any, **__: Any) -> dict[str, Any]:
        time.sleep(0.5)
        return {"ok": True}

    monkeypatch.setattr(client, "get", slow)

    async def three() -> float:
        start = time.perf_counter()
        await asyncio.gather(*(server.mcp.call_tool("get_profile", {}) for _ in range(3)))
        return time.perf_counter() - start

    assert asyncio.run(three()) < 1.2  # one after another would take 1.5 s


def test_threaded_tools_keep_their_arguments() -> None:
    schema = next(t for t in registered_tools() if t.name == "get_sleep").inputSchema
    assert set(schema["properties"]) == {"day", "raw"} and schema["required"] == ["day"]


def test_coordinates_never_reach_the_model_even_with_raw(monkeypatch: pytest.MonkeyPatch) -> None:
    class Reply:
        status_code, ok, content = 200, True, b"x"

        def json(self) -> Any:
            return {"summaryDTO": {"startLatitude": 12.345, "startLongitude": 67.891, "distance": 1.0}}

    client._cache.clear()
    monkeypatch.setattr(client, "_bearer", lambda force=False: "token")
    monkeypatch.setattr(client._session, "get", lambda url, **_: Reply())
    out = str(asyncio.run(server.mcp.call_tool("get_activity", {"activity_id": 1, "raw": True})))
    client._cache.clear()
    assert "distance" in out and "12.345" not in out and "67.891" not in out


def test_every_tool_has_a_description() -> None:
    for tool in registered_tools():
        assert len(tool.description or "") >= 20, f"{tool.name} needs a docstring for the model"


def test_tool_names_only_describe_reads() -> None:
    for tool in registered_tools():
        assert tool.name.startswith(READ_PREFIXES), f"{tool.name} doesn't look like a read"


@pytest.fixture
def http_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Reload the server module in HTTP mode, and put it back afterwards."""

    def load(secret: str, domain: str = "testserver") -> Any:
        monkeypatch.delenv("MCP_DOMAIN", raising=False)
        monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", domain)  # TestClient's host name
        monkeypatch.setenv("MCP_TRANSPORT", "http")
        monkeypatch.setenv("MCP_SECRET", secret)
        return importlib.reload(server)

    yield load
    monkeypatch.delenv("MCP_TRANSPORT")
    monkeypatch.delenv("MCP_SECRET")
    monkeypatch.delenv("RAILWAY_PUBLIC_DOMAIN", raising=False)
    importlib.reload(server)


@pytest.mark.parametrize("secret", ["", "short", "x" * 31, "y" * 31 + "!"])
def test_http_mode_refuses_a_weak_secret(http_server: Any, secret: str) -> None:
    with pytest.raises(SystemExit, match="MCP_SECRET must be"):
        http_server(secret)


def test_http_mode_serves_tools_only_under_the_secret_path(http_server: Any) -> None:
    secret = "s" * 40
    app = http_server(secret).mcp.streamable_http_app()
    headers = {"Accept": "application/json, text/event-stream"}
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    with TestClient(app) as browser:
        assert browser.get("/health").text == "ok"
        assert browser.post("/mcp", headers=headers, json=body).status_code == 404
        assert browser.post(f"/{'t' * 40}/mcp", headers=headers, json=body).status_code == 404
        assert browser.post(f"/{secret}/mcp", headers=headers, json=body).status_code == 200


LIST_TOOLS = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
ACCEPT = {"Accept": "application/json, text/event-stream"}


@pytest.mark.parametrize(
    ("extra", "status"),
    [
        ({"Host": "evil.example.com"}, 421),
        ({"Origin": "https://evil.example.com"}, 403),
        ({"Origin": "https://testserver"}, 200),
    ],
)
def test_http_mode_only_answers_to_its_own_domain(http_server: Any, extra: dict[str, str], status: int) -> None:
    secret = "s" * 40
    app = http_server(secret).mcp.streamable_http_app()
    with TestClient(app) as browser:
        reply = browser.post(f"/{secret}/mcp", headers={**ACCEPT, **extra}, json=LIST_TOOLS)
        assert reply.status_code == status


def test_without_a_domain_only_health_answers(http_server: Any, caplog: pytest.LogCaptureFixture) -> None:
    secret = "s" * 40
    app = http_server(secret, domain="").mcp.streamable_http_app()
    with TestClient(app) as browser:
        assert browser.get("/health").text == "ok"
        assert browser.post(f"/{secret}/mcp", headers=ACCEPT, json=LIST_TOOLS).status_code == 421
    assert "only /health" in caplog.text and secret not in caplog.text


def test_garmin_failures_reach_the_model_without_details(monkeypatch: pytest.MonkeyPatch) -> None:
    class Reply:
        status_code, ok, text = 500, False, "owner jane@example.com"

    client._cache.clear()
    monkeypatch.setattr(client, "_bearer", lambda force=False: "token")
    monkeypatch.setattr(client._session, "get", lambda url, **_: Reply())
    with pytest.raises(Exception, match="500") as caught:
        asyncio.run(server.mcp.call_tool("get_sleep", {"day": "2025-04-13"}))
    text = json.dumps(str(caught.value))
    assert "jane@" not in text and "sleep-service" not in text
