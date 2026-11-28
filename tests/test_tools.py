"""Rules every tool must follow, and how the remote (HTTP) server serves them."""

import asyncio
import json
import time
from typing import Any

import pytest
from starlette.testclient import TestClient

import client
import oauth
import server
import storage
from conftest import BASE, DOMAIN, SETUP, FakeGarmin, make_config, tokens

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


def test_local_and_remote_servers_offer_the_same_tools() -> None:
    remote = server.build_mcp(make_config(), oauth.Provider(DOMAIN, storage.data_dir(), SETUP))
    remote_tools = remote._tool_manager.list_tools()
    assert [t.name for t in remote_tools] == [t.name for t in registered_tools()]
    assert all(t.is_async and t.annotations == server.READ_ONLY for t in remote_tools)


def remote_call(browser: TestClient, token: str | None, method: str, params: Any = None, **headers: str) -> Any:
    sent = {"Accept": "application/json, text/event-stream", **headers}
    if token:
        sent["Authorization"] = f"Bearer {token}"
    return browser.post("/mcp", headers=sent, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def result(reply: Any) -> dict[str, Any]:
    assert reply.status_code == 200, reply.text
    body = reply.json() if reply.headers["content-type"].startswith("application/json") else None
    out: dict[str, Any] = (body or json.loads(reply.text.split("data: ", 1)[1]))["result"]
    return out


def test_tools_need_a_token_and_work_with_one(browser: TestClient, fake: FakeGarmin) -> None:
    assert remote_call(browser, None, "tools/list", {}).status_code == 401
    assert remote_call(browser, "made-up-token", "tools/list", {}).status_code == 401
    assert not fake.calls  # nothing reached Garmin
    token = tokens(browser)["access_token"]
    listed = result(remote_call(browser, token, "tools/list", {}))["tools"]
    assert len(listed) == len(registered_tools())
    out = result(remote_call(browser, token, "tools/call", {"name": "get_sleep", "arguments": {"day": "2025-04-13"}}))
    assert out["structuredContent"]["score"] == 82 and fake.calls


@pytest.mark.parametrize(
    ("extra", "status"),
    [
        ({"Host": "evil.example.com"}, 421),
        ({"Origin": "https://evil.example.com"}, 403),
        ({"Origin": BASE}, 200),
    ],
)
def test_remote_server_only_answers_to_its_own_domain(browser: TestClient, extra: dict[str, str], status: int) -> None:
    token = tokens(browser)["access_token"]
    assert remote_call(browser, token, "tools/list", {}, **extra).status_code == status


def test_without_a_domain_only_health_answers() -> None:
    with TestClient(server.create_app(make_config(domain="")), base_url=BASE) as remote:
        assert remote.get("/health").text == "ok"
        assert remote_call(remote, None, "tools/list", {}).status_code == 404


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
