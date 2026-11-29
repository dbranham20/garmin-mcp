"""Sign-in settings, the state file on the volume, and the plain HTTP routes."""

from __future__ import annotations

import logging
import os
import stat
from pathlib import Path

import pytest
from starlette.testclient import TestClient

import auth
import config
import oauth
import server
import storage
from conftest import BASE, make_config


def test_health(browser: TestClient) -> None:
    assert browser.get("/health").text == "ok"


def test_sign_in_config_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MCP_DOMAIN", raising=False)
    monkeypatch.delenv("MCP_NAME", raising=False)
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "My-App.up.railway.app")
    monkeypatch.setenv("SETUP_SECRET", "  " + "a" * 40 + "  ")
    loaded = config.load()
    assert loaded.domain == "my-app.up.railway.app" and loaded.setup_secret == "a" * 40
    assert loaded.name == config.DEFAULT_NAME and loaded.sign_in_problems() == []
    monkeypatch.setenv("MCP_DOMAIN", "custom.example.com")
    assert config.load().domain == "custom.example.com"


def test_sign_in_problems_name_what_is_missing() -> None:
    problems = make_config(domain="", setup_secret="short").sign_in_problems()
    assert any("MCP_DOMAIN" in p for p in problems) and any("SETUP_SECRET" in p for p in problems)
    assert make_config(setup_secret="a" * 31).sign_in_problems()
    assert make_config(setup_secret="a" * 31 + "!").sign_in_problems()


def test_an_empty_secret_never_matches_an_empty_code(tmp_path: Path) -> None:
    broken = make_config(setup_secret="")
    sign_in = auth.SignIn(broken, oauth.Provider(broken.domain, tmp_path, broken.setup_secret))
    assert sign_in._code_matches("") is False and sign_in._code_matches(" ") is False


def test_a_leftover_mcp_secret_is_flagged_but_never_logged(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    old = "m" * 40
    monkeypatch.setenv("MCP_SECRET", old)
    with caplog.at_level(logging.WARNING), TestClient(server.create_app(make_config()), base_url=BASE) as remote:
        assert remote.post(f"/{old}/mcp", json={}).status_code == 404  # the old address no longer exists
    assert "MCP_SECRET is no longer used" in caplog.text and old not in caplog.text


def test_misconfiguration_is_logged_without_the_secret(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        server.create_app(make_config(domain="", setup_secret="tooshort-secret"))
    assert "MCP endpoint disabled" in caplog.text and "tooshort-secret" not in caplog.text


def test_railway_requires_a_volume(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("DATA_DIR")
    monkeypatch.setenv("RAILWAY_ENVIRONMENT_ID", "x")
    with pytest.raises(RuntimeError, match="volume"):
        storage.data_dir()
    monkeypatch.setenv("RAILWAY_VOLUME_MOUNT_PATH", str(tmp_path))
    assert storage.data_dir() == tmp_path


def test_local_runs_use_a_hidden_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATA_DIR")
    assert storage.data_dir() == Path(".data")


def test_files_are_owner_only_and_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "state.json"
    storage.write_json(path, {"a": 1})
    assert storage.read_json(path) == {"a": 1}
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert not [p for p in path.parent.iterdir() if p.name.startswith(".tmp-")]


def test_missing_or_corrupt_files_read_as_none(tmp_path: Path) -> None:
    assert storage.read_json(tmp_path / "missing.json") is None
    (tmp_path / "bad.json").write_text("{not json")
    assert storage.read_json(tmp_path / "bad.json") is None


def test_failed_write_leaves_no_temp_file(tmp_path: Path) -> None:
    with pytest.raises(TypeError):
        storage.write_json(tmp_path / "x.json", {"bad": object()})
    assert list(tmp_path.iterdir()) == []


def test_unknown_routes_are_404(browser: TestClient) -> None:
    assert browser.get("/.data/oauth.json").status_code == 404
    assert browser.get("/oauth.json").status_code == 404


def test_health_answers_any_host_name(browser: TestClient) -> None:
    """Railway's health check uses its own host name."""
    assert browser.get("/health", headers={"Host": "healthcheck.railway.app"}).text == "ok"


def test_the_mcp_library_does_not_log_at_info() -> None:
    # Request paths carry one-time codes. Importing the server builds the local (stdio) server too, and the
    # first FastMCP to start sets the log level for the whole process.
    assert logging.getLogger().getEffectiveLevel() >= logging.WARNING
    assert logging.getLogger("mcp.server.lowlevel.server").getEffectiveLevel() >= logging.WARNING
