"""Security rules for connecting. If one of these fails, the change is unsafe: fix the code, not the test."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from starlette.testclient import TestClient

import oauth
import server
from conftest import (
    BASE,
    CALLBACK,
    SETUP,
    authorize,
    call,
    connect,
    consent,
    exchange,
    make_config,
    query,
    refresh,
    register,
    tokens,
)


def test_mcp_requires_a_token_and_advertises_discovery(browser: TestClient) -> None:
    refused = call(browser, None)
    assert refused.status_code == 401
    assert f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp"' in refused.headers["www-authenticate"]
    assert browser.get("/.well-known/oauth-protected-resource/mcp").json()["resource"] == f"{BASE}/mcp"
    metadata = browser.get("/.well-known/oauth-authorization-server").json()
    assert metadata["registration_endpoint"] == f"{BASE}/register"
    assert metadata["code_challenge_methods_supported"] == ["S256"]
    assert call(browser, "made-up-token").status_code == 401


def test_full_flow_and_tokens_are_stored_only_as_hashes(browser: TestClient, tmp_path: Any) -> None:
    issued = tokens(browser)
    assert call(browser, issued["access_token"]).status_code == 200
    stored = (tmp_path / "data" / "oauth.json").read_text()
    assert issued["access_token"] not in stored and issued["refresh_token"] not in stored
    assert SETUP not in stored


def test_codes_are_single_use(browser: TestClient) -> None:
    client_id, code = connect(browser)
    assert exchange(browser, client_id, code).status_code == 200
    assert exchange(browser, client_id, code).status_code == 400


def test_wrong_pkce_verifier_is_refused(browser: TestClient) -> None:
    client_id, code = connect(browser)
    assert exchange(browser, client_id, code, "w" * 64).status_code == 400


def test_refresh_rotates_and_old_tokens_stop_working(browser: TestClient) -> None:
    first = tokens(browser)
    second = refresh(browser, first["client_id"], first["refresh_token"]).json()
    assert call(browser, second["access_token"]).status_code == 200
    assert call(browser, first["access_token"]).status_code == 401
    reused = refresh(browser, first["client_id"], first["refresh_token"])
    assert reused.status_code == 400 and reused.json()["error"] == "invalid_grant"


def test_refresh_token_is_bound_to_its_client(browser: TestClient) -> None:
    issued = tokens(browser)
    other = register(browser).json()["client_id"]
    assert refresh(browser, other, issued["refresh_token"]).status_code == 400


def test_revoking_one_token_ends_its_whole_grant(tmp_path: Any) -> None:
    provider = oauth.Provider("app.example.com", tmp_path, SETUP)
    issued = provider._issue(provider._load(), "client-1", [oauth.SCOPE])
    access = asyncio.run(provider.load_access_token(issued.access_token))
    assert access is not None
    asyncio.run(provider.revoke_token(access))
    assert asyncio.run(provider.load_access_token(issued.access_token)) is None
    assert provider._find("refresh", str(issued.refresh_token)) is None


@pytest.mark.parametrize(
    "redirect",
    [
        "https://evil.example.com/callback",
        "https://claude.ai.evil.example.com/api/mcp/auth_callback",
        "http://localhost.evil.example.com/callback",
        "http://localhost@evil.example.com/callback",
        "https://claude.ai/api/mcp/auth_callback?next=x",
        "http://192.168.1.5/callback",
        "http://localhost:3118/other",
    ],
)
def test_other_redirects_cannot_register(browser: TestClient, redirect: str) -> None:
    assert register(browser, redirect).status_code == 400


def test_claude_code_loopback_can_register(browser: TestClient) -> None:
    assert register(browser, "http://localhost:3118/callback").status_code == 201


def test_oversized_registration_is_refused(browser: TestClient) -> None:
    reply = browser.post("/register", json={"client_name": "x" * 10_000, "redirect_uris": [CALLBACK]})
    assert reply.status_code == 400


def test_registration_is_capped_but_keeps_connected_clients(
    browser: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(oauth, "MAX_CLIENTS", 3)
    issued = tokens(browser)
    for _ in range(6):
        assert register(browser).status_code == 201
    assert refresh(browser, issued["client_id"], issued["refresh_token"]).status_code == 200


# ---------------------------------------------------------------- the setup code


@pytest.mark.parametrize("code", [None, "", " ", "wrong" * 10, SETUP[:-1], SETUP + "x"])
def test_wrong_or_missing_setup_code_is_refused(browser: TestClient, code: str | None) -> None:
    client_id = register(browser).json()["client_id"]
    refused = consent(browser, authorize(browser, client_id), code)
    assert refused.status_code == 403 and "location" not in refused.headers


def test_setup_code_is_required_on_every_connection(browser: TestClient) -> None:
    connect(browser)  # the first connection succeeds with the code
    client_id = register(browser).json()["client_id"]
    again = consent(browser, authorize(browser, client_id), None)
    assert again.status_code == 403 and "location" not in again.headers


def test_deny_returns_to_claude_without_a_code(browser: TestClient) -> None:
    client_id = register(browser).json()["client_id"]
    back = consent(browser, authorize(browser, client_id), None, action="deny")
    assert back.status_code == 303
    assert query(back.headers["location"]) == {"error": "access_denied", "state": "claude-state"}


def test_consent_form_cannot_be_submitted_from_another_site(browser: TestClient) -> None:
    client_id = register(browser).json()["client_id"]
    request_id = authorize(browser, client_id)
    data = {"request": request_id, "setup_code": SETUP, "form_token": "guess", "action": "allow"}
    forged = browser.post("/connect", data=data)
    assert forged.status_code == 400 and "location" not in forged.headers


def test_expired_or_unknown_request_is_refused(browser: TestClient) -> None:
    assert browser.get("/connect", params={"request": "nope"}).status_code == 400
    client_id = register(browser).json()["client_id"]
    request_id = authorize(browser, client_id)
    assert consent(browser, request_id).status_code == 303
    assert browser.get("/connect", params={"request": request_id}).status_code == 400  # already used


def test_consent_page_escapes_client_name_and_cannot_be_framed(browser: TestClient) -> None:
    client_id = browser.post(
        "/register", json={"client_name": "<script>x</script>", "redirect_uris": [CALLBACK]}
    ).json()["client_id"]
    shown = browser.get("/connect", params={"request": authorize(browser, client_id)})
    assert "<script>" not in shown.text and "claude.ai" in shown.text
    assert shown.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in shown.headers["content-security-policy"]
    assert shown.headers["cache-control"] == "no-store"


def test_loopback_redirect_shows_a_warning(browser: TestClient) -> None:
    client_id = register(browser, "http://localhost:3118/callback").json()["client_id"]
    shown = browser.get("/connect", params={"request": authorize(browser, client_id, "http://localhost:3118/callback")})
    assert "program on this computer" in shown.text


@pytest.mark.parametrize(
    ("redirect", "origin"),
    [
        (CALLBACK, "https://claude.ai"),
        ("http://localhost:3118/callback", "http://localhost:3118"),
        ("http://127.0.0.1/callback", "http://127.0.0.1"),
    ],
)
def test_consent_form_may_only_lead_to_the_waiting_return_address(
    browser: TestClient, redirect: str, origin: str
) -> None:
    # Without the return address here, Chromium silently drops the redirect after Allow or Deny.
    client_id = register(browser, redirect).json()["client_id"]
    request_id = authorize(browser, client_id, redirect)
    shown = browser.get("/connect", params={"request": request_id})
    refused = browser.post("/connect", data={"request": request_id, "form_token": "guess"})
    for reply in (shown, refused):  # the form is shown again after a mistake
        policy = reply.headers["content-security-policy"]
        assert f"form-action 'self' {origin};" in policy
        assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy


def test_changing_setup_secret_ends_every_connection(browser: TestClient) -> None:
    issued = tokens(browser)
    rotated = make_config(setup_secret="t" * 40)
    with TestClient(server.create_app(rotated), base_url=BASE) as fresh:
        assert call(fresh, issued["access_token"]).status_code == 401
        # The client registration is gone too, so this is refused as an unknown client.
        assert refresh(fresh, issued["client_id"], issued["refresh_token"]).status_code == 401


def test_same_setup_secret_keeps_connections_across_restarts(browser: TestClient) -> None:
    issued = tokens(browser)
    with TestClient(server.create_app(make_config()), base_url=BASE) as restarted:
        assert call(restarted, issued["access_token"]).status_code == 200


def test_other_host_names_are_rejected(browser: TestClient) -> None:
    issued = tokens(browser)
    headers = {
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {issued['access_token']}",
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    other_host = browser.post("/mcp", headers={**headers, "Host": "evil.example.com"}, json=body)
    assert other_host.status_code == 421
    other_origin = browser.post("/mcp", headers={**headers, "Origin": "https://evil.example.com"}, json=body)
    assert other_origin.status_code == 403


# ---------------------------------------------------------------- misconfigured servers stay closed


@pytest.mark.parametrize("changes", [{"domain": ""}, {"setup_secret": ""}, {"setup_secret": "short"}])
def test_misconfigured_server_serves_only_health(changes: dict[str, str]) -> None:
    with TestClient(server.create_app(make_config(**changes)), base_url=BASE) as client:
        assert client.get("/health").text == "ok"
        assert call(client, None).status_code == 404
        assert client.get("/connect", params={"request": "x"}).status_code == 404
        assert client.post("/register", json={"redirect_uris": [CALLBACK]}).status_code == 404


# ---------------------------------------------------------------- strangers can't crowd out the owner


def test_one_client_cannot_push_out_another_clients_request(browser: TestClient) -> None:
    owner_request = authorize(browser, register(browser).json()["client_id"])
    stranger = register(browser).json()["client_id"]
    for _ in range(oauth.MAX_PENDING + 20):
        authorize(browser, stranger)
    assert browser.get("/connect", params={"request": owner_request}).status_code == 200


def test_a_client_keeps_only_its_newest_requests(browser: TestClient) -> None:
    client_id = register(browser).json()["client_id"]
    first, second, third = (authorize(browser, client_id) for _ in range(3))
    assert browser.get("/connect", params={"request": first}).status_code == 400
    assert browser.get("/connect", params={"request": second}).status_code == 200
    assert browser.get("/connect", params={"request": third}).status_code == 200


def test_when_full_the_busiest_client_gives_way(browser: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oauth, "MAX_PENDING", 3)
    owner_request = authorize(browser, register(browser).json()["client_id"])
    busy = register(browser).json()["client_id"]
    busy_first, busy_second = authorize(browser, busy), authorize(browser, busy)
    authorize(browser, register(browser).json()["client_id"])  # the server is full now
    assert browser.get("/connect", params={"request": owner_request}).status_code == 200
    assert browser.get("/connect", params={"request": busy_first}).status_code == 400
    assert browser.get("/connect", params={"request": busy_second}).status_code == 200
