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
        if self.error:
            raise self.error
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


LEAKY = f"HTTPSConnectionPool(host='garmin.test'): url: /a?date=2025-04-16 header 'ApiKey {KEY}'"


def assert_safe(error: BaseException) -> None:
    text = str(error)
    for private in (KEY, "garmin.test", "date=", "secret body"):
        assert private not in text


@pytest.mark.parametrize(
    "failure",
    [requests.ConnectionError(LEAKY), requests.Timeout(LEAKY), requests.exceptions.InvalidHeader(LEAKY)],
)
def test_network_errors_get_a_fixed_message(session: FakeSession, failure: Exception) -> None:
    session.error = failure
    with pytest.raises(client.GarminError, match="Could not reach Garmin") as caught:
        client.get("/a")
    assert_safe(caught.value)
    assert caught.value.__suppress_context__  # the original must not show up in a logged traceback either


@pytest.mark.parametrize("method", [client.get, client.get_bytes])
def test_network_errors_after_sign_in_are_replaced(session: FakeSession, method: Any) -> None:
    client.get("/warm-up")
    session.error = requests.ConnectionError(LEAKY)
    with pytest.raises(client.GarminError, match="Could not reach Garmin") as caught:
        method("/a")
    assert_safe(caught.value)


@pytest.mark.parametrize(
    ("status", "reason"),
    [(403, "isn't allowed"), (404, "nothing for that request"), (429, "rate limit"), (500, "returned an error")],
)
def test_error_responses_never_include_the_body_or_path(
    session: FakeSession, monkeypatch: pytest.MonkeyPatch, status: int, reason: str
) -> None:
    monkeypatch.setattr(session, "get", lambda url, **_: Reply(status, text="owner jane@example.com"))
    with pytest.raises(client.GarminError, match=reason) as caught:
        client.get("/private-path")
    assert str(status) in str(caught.value)
    assert "jane@" not in str(caught.value) and "private-path" not in str(caught.value)


def test_a_reply_that_is_not_json_is_explained(session: FakeSession, monkeypatch: pytest.MonkeyPatch) -> None:
    class Html(Reply):
        def json(self) -> Any:
            raise requests.exceptions.JSONDecodeError("Expecting value", "<html>jane@example.com", 0)

    monkeypatch.setattr(session, "get", lambda url, **_: Html())
    with pytest.raises(client.GarminError, match="isn't JSON") as caught:
        client.get("/a")
    assert "jane@" not in str(caught.value)


def test_an_unreadable_key_file_is_explained(
    session: FakeSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("GARMIN_PERSONAL_API_KEY")
    key_file = tmp_path / "key"
    key_file.write_bytes(b"\xff\xfe\x00")
    monkeypatch.setattr(client, "KEY_FILE", key_file)
    with pytest.raises(client.GarminError, match="Could not read the API key file"):
        client.get("/a")
    assert not session.posts


def test_location_fields_are_removed_before_caching(session: FakeSession, monkeypatch: pytest.MonkeyPatch) -> None:
    activity = {
        "activityId": 1,
        "startLatitude": 1.5,
        "startLongitude": 2.5,
        "endLatitude": 1.5,
        "summaryDTO": {"maxLongitude": 2.5, "distance": 5000.0, "latestValue": 40},
        "geoPolylineDTO": {"polyline": [{"lat": 1.5, "lon": 2.5}]},
        "points": [{"decimalLatitude": 1.5, "lat": 1.5, "lng": 2.5, "startPoint": {}, "elevationGain": 3}],
    }
    clean = {"activityId": 1, "summaryDTO": {"distance": 5000.0, "latestValue": 40}, "points": [{"elevationGain": 3}]}
    monkeypatch.setattr(session, "get", lambda url, **_: Reply(200, activity))
    assert client.get("/a") == clean
    assert client.get("/a") == clean  # the cached copy is clean too
