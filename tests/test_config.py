"""The settings and the token file."""

import os

import pytest

from fake_bot_api import make_token
from orberad_telegram import config


def test_defaults_are_off_and_point_at_telegram():
    settings = config.parse({})
    assert settings == config.Settings()
    assert not settings.enabled and settings.api_base == "https://api.telegram.org"


def test_every_key_but_the_delay_is_file_only():
    web = {
        name for name, rule in config.SCHEMA["properties"].items() if not rule.get("x-file-only")
    }
    assert web == {"delay_s"}


def test_the_web_overlay_changes_only_the_delay():
    files = {"token_file": "~/bot-key", "names_only": True}
    view = {
        "token_file": "/tmp/other",
        "api_base": "https://example.com",
        "names_only": False,
        "enabled": True,
        "browser": "/usr/bin/true",
        "web_url": "https://example.com",
        "delay_s": 90,
    }
    settings = config.parse(files, view)
    assert settings == config.Settings(token_file="~/bot-key", names_only=True, delay_s=90)


@pytest.mark.parametrize(
    "value",
    [
        "http://example.com",
        "ftp://127.0.0.1",
        "https://alice@example.com",
        "https://example.com/?a=1",
        "https://example.com:99999",
        "http://127.0.0.1.example.com",
        "https:// example.com",
        7,
    ],
)
def test_an_api_base_that_is_not_https_or_loopback_is_refused(value):
    assert config.parse({"api_base": value}).api_base == ""


@pytest.mark.parametrize(
    "value", ["http://127.0.0.1:8099", "http://[::1]:8099", "http://localhost:1", "https://box2/x/"]
)
def test_https_and_loopback_are_accepted(value):
    assert config.parse({"api_base": value}).api_base == value.rstrip("/")


def test_values_of_the_wrong_type_fail_closed():
    settings = config.parse(
        {"enabled": "yes", "names_only": "false", "browser": "chromium", "web_url": "javascript:x"},
        {"delay_s": True},
    )
    assert not settings.enabled and settings.names_only
    assert (settings.browser, settings.web_url, settings.delay_s) == ("", "", 20)


def test_the_delay_is_held_in_its_range():
    assert config.parse({}, {"delay_s": -5}).delay_s == 0
    assert config.parse({}, {"delay_s": 10**9}).delay_s == 3600


def _key_file(tmp_path, text, mode=0o600):
    path = tmp_path / "bot-key"
    path.write_text(text)
    path.chmod(mode)
    return str(path)


def test_a_private_token_file_is_read(tmp_path):
    token = make_token()
    assert config.read_token(_key_file(tmp_path, token + "\n")) == token


def test_a_token_file_of_another_account_is_refused(tmp_path, monkeypatch):
    path = _key_file(tmp_path, make_token())
    monkeypatch.setattr(config.os, "getuid", lambda: os.stat(path).st_uid + 1)
    with pytest.raises(config.TokenError, match="another account"):
        config.read_token(path)


def test_a_token_file_under_home(tmp_path):
    token = make_token()
    path = os.path.join(os.environ["HOME"], "bot-key")
    with open(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), "w") as file:
        file.write(token)
    assert config.read_token("~/bot-key") == token


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o666, 0o620])
def test_a_token_file_others_can_read_is_refused(tmp_path, mode):
    token = make_token()
    with pytest.raises(config.TokenError, match="chmod 600") as refused:
        config.read_token(_key_file(tmp_path, token, mode))
    assert token not in str(refused.value)


@pytest.mark.parametrize(
    "content", ["", "hello", "1234567:short", "a token and more", b"\xff\xfe".decode("latin1")]
)
def test_a_file_that_is_no_token_is_refused_without_its_content(tmp_path, content):
    with pytest.raises(config.TokenError) as refused:
        config.read_token(_key_file(tmp_path, content))
    assert "does not hold a bot token" in str(refused.value)
    assert not content or content not in str(refused.value)


def test_a_token_with_a_second_line_or_far_too_long_is_refused(tmp_path):
    for text in (make_token() + "\nmore", make_token() + " " * 5000):
        with pytest.raises(config.TokenError):
            config.read_token(_key_file(tmp_path, text))


@pytest.mark.parametrize("path", ["", "relative/key", "/nonexistent/key"])
def test_no_file_no_relative_path(path):
    with pytest.raises(config.TokenError):
        config.read_token(path)


def test_a_directory_and_a_pipe_are_refused_without_waiting(tmp_path):
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe, 0o600)
    for path in (tmp_path, pipe):
        with pytest.raises(config.TokenError, match="not a regular file"):
            config.read_token(str(path))
