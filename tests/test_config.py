"""Settings: typos fall back safely, empty variables count as unset, and plain HTTP is refused."""

import importlib.util
import logging
import sys

import pytest

import config

NAMES = (
    "GARMIN_CACHE_SECONDS",
    "GARMIN_PERSONAL_API_BASE_URL",
    "MCP_DOMAIN",
    "PORT",
    "RAILWAY_PUBLIC_DOMAIN",
    "USER_TZ",
)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("value", [None, "", "   "])
def test_unset_and_empty_variables_use_defaults(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, value: str | None
) -> None:
    if value is not None:
        for name in NAMES:
            monkeypatch.setenv(name, value)
    assert config.cache_seconds() == config.DEFAULT_CACHE_SECONDS
    assert config.port() == config.DEFAULT_PORT
    assert str(config.user_tz()) == config.DEFAULT_TZ
    assert config.api_base_url() == config.DEFAULT_BASE_URL
    assert config.public_domain() == ""
    assert not caplog.records


@pytest.mark.parametrize("value", ["5m", "-1", "1.5", "²", "9" * 40])
def test_a_mistyped_number_falls_back_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, value: str
) -> None:
    monkeypatch.setenv("GARMIN_CACHE_SECONDS", value)
    with caplog.at_level(logging.WARNING):
        assert config.cache_seconds() == config.DEFAULT_CACHE_SECONDS
    assert "GARMIN_CACHE_SECONDS" in caplog.text and value not in caplog.text


def test_zero_turns_caching_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GARMIN_CACHE_SECONDS", "0")
    assert config.cache_seconds() == 0


@pytest.mark.parametrize("value", ["Eastern", "Australia", "../etc/passwd", "x" * 500])
def test_a_mistyped_time_zone_falls_back_with_a_warning(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, value: str
) -> None:
    monkeypatch.setenv("USER_TZ", value)
    assert str(config.user_tz()) == config.DEFAULT_TZ
    assert "USER_TZ" in caplog.text and value not in caplog.text


def test_a_valid_time_zone_is_used(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USER_TZ", "Europe/London")
    assert str(config.user_tz()) == "Europe/London"


@pytest.mark.parametrize(
    "url", ["http://garmin.test", "garmin.test", "ftp://garmin.test", "https://", "https://key@garmin.test"]
)
def test_the_api_address_must_be_https(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv("GARMIN_PERSONAL_API_BASE_URL", url)
    with pytest.raises(SystemExit, match="https://") as caught:
        config.api_base_url()
    assert "key@" not in str(caught.value)


def test_an_https_api_address_is_accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GARMIN_PERSONAL_API_BASE_URL", "https://garmin.test:8443/api/")
    assert config.api_base_url() == "https://garmin.test:8443/api"


def test_a_custom_domain_overrides_railways(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RAILWAY_PUBLIC_DOMAIN", "app.up.railway.app")
    assert config.public_domain() == "app.up.railway.app"
    monkeypatch.setenv("MCP_DOMAIN", "https://MCP.example.com/")
    assert config.public_domain() == "mcp.example.com"


def test_the_server_starts_with_mistyped_optional_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    import client
    import fmt

    # Reloading would replace classes other tests hold on to, so check the import-time calls on copies.
    monkeypatch.setenv("GARMIN_CACHE_SECONDS", "5m")
    monkeypatch.setenv("USER_TZ", "Eastern")
    for module in (client, fmt):
        spec = importlib.util.spec_from_file_location(f"copy_of_{module.__name__}", str(module.__file__))
        assert spec and spec.loader
        copy = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, spec.name, copy)
        spec.loader.exec_module(copy)
