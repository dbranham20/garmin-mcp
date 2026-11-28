"""How the Garmin client talks to the outside world. Garmin is faked; nothing leaves the machine."""

import base64
import json
from pathlib import Path
from typing import Any

import pytest
import requests

import client

KEY = "test-api-key-123"


def jwt(exp: float) -> str:
    body = base64.urlsafe_b64encode(json.dumps({"exp": exp}).encode()).decode().rstrip("=")
    return f"header.{body}.signature"


class Reply:
    def __init__(self, status: int = 200, body: Any = None, text: str = "", content: bytes = b"x"):
        self.status_code, self.ok, self._body, self.content = status, status < 400, body, content
        self.text = text or f"secret body {KEY}"

    def json(self) -> Any:
        return self._body


class FakeSession:
    """Stands in for requests.Session: a token endpoint and a JSON API."""

    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self.gets: list[dict[str, Any]] = []
        self.tokens = 0
        self.status, self.reject_once = 200, False
        self.error: Exception | None = None

    def post(self, url: str, **kwargs: Any) -> Reply:
        self.posts.append({"url": url, **kwargs})
        if self.error:
            raise self.error
        self.tokens += 1
        return Reply(text=jwt(4_000_000_000) if self.status < 400 else "nope", status=self.status)

    def get(self, url: str, **kwargs: Any) -> Reply:
        self.gets.append({"url": url, **kwargs})
        if self.reject_once:
            self.reject_once = False
            return Reply(401)
        return Reply(200, {"ok": True, "url": url})


@pytest.fixture
def session(monkeypatch: pytest.MonkeyPatch) -> FakeSession:
    fake = FakeSession()
    monkeypatch.setattr(client, "_session", fake)
    monkeypatch.setattr(client, "_token", None)
    monkeypatch.setattr(client, "_token_exp", 0.0)
    monkeypatch.setenv("GARMIN_PERSONAL_API_KEY", KEY)
    client._cache.clear()
    return fake


def test_every_request_has_a_timeout_and_the_key_stays_in_headers(session: FakeSession) -> None:
    client.get("/x", {"date": "2025-04-16"})
    assert session.posts[0]["timeout"] == client.TIMEOUT and session.gets[0]["timeout"] == client.TIMEOUT
    assert session.posts[0]["headers"]["Authorization"] == f"ApiKey {KEY}"
    assert KEY not in session.gets[0]["url"] and KEY not in str(session.gets[0]["params"])
    assert session.gets[0]["headers"]["Authorization"].startswith("Bearer header.")


def test_the_token_is_reused_until_close_to_expiry(session: FakeSession) -> None:
    client.get("/a", cache=False)
    client.get("/b", cache=False)
    assert session.tokens == 1


def test_a_rejected_token_is_replaced_once(session: FakeSession) -> None:
    client.get("/a")
    session.reject_once = True
    assert client.get("/b")["ok"] is True
    assert session.tokens == 2 and len(session.gets) == 3


def test_reads_are_cached(session: FakeSession, monkeypatch: pytest.MonkeyPatch) -> None:
    client.get("/a", {"d": "1"})
    client.get("/a", {"d": "1"})
    assert len(session.gets) == 1
    client.get("/a", {"d": "2"})
    assert len(session.gets) == 2
    monkeypatch.setattr(client, "CACHE_MAX", 2)
    client.get("/c")
    assert len(client._cache) == 2


def test_binary_downloads_are_not_cached(session: FakeSession) -> None:
    assert client.get_bytes("/file") == b"x"
    client.get_bytes("/file")
    assert len(session.gets) == 2


def test_a_bad_key_explains_without_echoing_it(session: FakeSession) -> None:
    session.status = 401
    with pytest.raises(client.GarminError, match="Token request failed \\(401\\)") as caught:
        client.get("/a")
    assert KEY not in str(caught.value)


def test_missing_key_is_explained(session: FakeSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY")
    monkeypatch.setattr(client, "KEY_FILE", tmp_path / "missing")
    with pytest.raises(client.GarminError, match="No Garmin Personal API key"):
        client.get("/a")
    assert not session.posts


def test_key_can_come_from_a_file(session: FakeSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY")
    key_file = tmp_path / "key"
    key_file.write_text(f"  {KEY}\n")
    monkeypatch.setattr(client, "KEY_FILE", key_file)
    client.get("/a")
    assert session.posts[0]["headers"]["Authorization"] == f"ApiKey {KEY}"


def test_unreadable_token_expiry_falls_back_to_a_day() -> None:
    assert client._jwt_exp("not-a-jwt") > client._jwt_exp(jwt(0))


def test_api_errors_include_status(session: FakeSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "get", lambda url, **_: Reply(500))
    with pytest.raises(client.GarminError, match="500"):
        client.get("/a")


def test_empty_responses_are_none(session: FakeSession, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session, "get", lambda url, **_: Reply(204, content=b""))
    assert client.get("/a") is None


def test_network_errors_raise(session: FakeSession) -> None:
    session.error = requests.ConnectionError("down")
    with pytest.raises(requests.ConnectionError):
        client.get("/a")
