"""Rules every tool must follow, and how the server starts in HTTP mode."""

import asyncio
import importlib
from collections.abc import Iterator
from typing import Any

import pytest
from starlette.testclient import TestClient

import server

READ_PREFIXES = ("get_", "search_", "morning_", "race_", "recent_", "today")


def registered_tools() -> list[Any]:
    return list(asyncio.run(server.mcp.list_tools()))


def test_every_tool_is_marked_read_only() -> None:
    for tool in registered_tools():
        hints = tool.annotations
        assert hints and hints.readOnlyHint is True and hints.destructiveHint is False, tool.name


def test_every_tool_has_a_description() -> None:
    for tool in registered_tools():
        assert len(tool.description or "") >= 20, f"{tool.name} needs a docstring for the model"


def test_tool_names_only_describe_reads() -> None:
    for tool in registered_tools():
        assert tool.name.startswith(READ_PREFIXES), f"{tool.name} doesn't look like a read"


@pytest.fixture
def http_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Reload the server module in HTTP mode, and put it back afterwards."""

    def load(secret: str) -> Any:
        monkeypatch.setenv("MCP_TRANSPORT", "http")
        monkeypatch.setenv("MCP_SECRET", secret)
        return importlib.reload(server)

    yield load
    monkeypatch.delenv("MCP_TRANSPORT")
    monkeypatch.delenv("MCP_SECRET")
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
