"""The settings of `[plugins.telegram]` and the token file they name.

Everything but `delay_s` names a file, an address or a program, or widens what leaves the computer.
Those values are read from the config files' own section and never from what the web page saved.
"""

from __future__ import annotations

import ipaddress
import os
import re
import stat
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from agentctl_core.kernel.errors import NoHome
from agentctl_core.kernel.paths import expand_user

API_BASE = "https://api.telegram.org"
DELAY_S = 20
DELAY_MAX = 3600
TOKEN_FILE_MAX = 4096
TOKEN = re.compile(r"[0-9]{1,20}:[A-Za-z0-9_-]{30,64}")


def _file_only(kind: str, default: Any, description: str) -> dict[str, Any]:
    rule = {"type": kind, "default": default, "description": description}
    return {**rule, "x-file-only": True, "x-restart": True}


SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "enabled": _file_only("boolean", False, "Run the Telegram bot in the web server"),
        "token_file": _file_only("string", "", "File with the bot token (mode 600)"),
        "api_base": _file_only("string", API_BASE, "Address of the Bot API"),
        "names_only": _file_only("boolean", False, "Send no text of any agent"),
        "web_url": _file_only("string", "", "Address of this server, for an Open page button"),
        "browser": _file_only("string", "", "Chromium that draws screens; empty: screens as text"),
        "delay_s": {
            "type": "integer",
            "default": DELAY_S,
            "minimum": 0,
            "maximum": DELAY_MAX,
            "description": "Seconds a state must hold before the chat is told",
            "x-restart": True,
        },
    },
}


@dataclass(frozen=True)
class Settings:
    enabled: bool = False
    token_file: str = ""
    api_base: str = API_BASE  # "" when what the config names is not acceptable
    names_only: bool = False
    web_url: str = ""
    browser: str = ""
    delay_s: int = DELAY_S


def _url(value: str) -> tuple[str, str]:
    """(scheme, the address without a trailing "/"), or ("", "") when it is no plain address."""
    if any(c.isspace() or not c.isprintable() for c in value) or "?" in value or "#" in value:
        return "", ""
    try:
        parts = urlsplit(value)
        _ = parts.port  # raises on a port that is no number or out of range
    except ValueError:
        return "", ""
    if parts.scheme not in ("http", "https") or not parts.hostname or "@" in parts.netloc:
        return "", ""
    return parts.scheme, value.rstrip("/")


def _loopback(value: str) -> bool:
    host = urlsplit(value).hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def api_base(value: object) -> str:
    """https, or http to this computer only; "" for anything else."""
    if value in (None, ""):
        return API_BASE
    scheme, url = _url(value) if isinstance(value, str) else ("", "")
    if scheme == "https" or (scheme == "http" and _loopback(url)):
        return url
    return ""


def parse(files: Mapping[str, Any], view: Mapping[str, Any] | None = None) -> Settings:
    """`files`: the section of the config files; `view`: the same with what the web saved."""
    view = files if view is None else view

    def text(name: str) -> str:
        value = files.get(name, "")
        return value if isinstance(value, str) else ""

    delay = view.get("delay_s", DELAY_S)
    if isinstance(delay, bool) or not isinstance(delay, int):
        delay = DELAY_S
    scheme, web_url = _url(text("web_url"))
    browser = text("browser")
    return Settings(
        enabled=files.get("enabled") is True,
        token_file=text("token_file"),
        api_base=api_base(files.get("api_base")),
        # anything but false keeps the text in: a typo must not open the door
        names_only=files.get("names_only", False) is not False,
        web_url=web_url if scheme else "",
        browser=browser if os.path.isabs(browser) else "",
        delay_s=min(max(delay, 0), DELAY_MAX),
    )


class TokenError(Exception):
    """Why the token file cannot be used. The text never quotes the file."""


def read_token(path: str) -> str:
    """The token in `path`: a regular file of this account that nobody else may read."""
    if not path:
        raise TokenError("no token_file is set in config.toml")
    try:
        full = expand_user(path)
    except NoHome:
        raise TokenError("token_file needs HOME, which is not set") from None
    if not os.path.isabs(full):
        raise TokenError("token_file must be an absolute path or start with ~/")
    try:
        # O_NONBLOCK: a pipe put in the file's place must not hang the reader
        fd = os.open(full, os.O_RDONLY | os.O_NONBLOCK)
        try:
            found = os.fstat(fd)
            if not stat.S_ISREG(found.st_mode):
                raise TokenError("the token file is not a regular file")
            if found.st_uid != os.getuid():
                raise TokenError("the token file belongs to another account")
            if found.st_mode & 0o077:
                raise TokenError("others may read the token file: chmod 600 it")
            data = os.read(fd, TOKEN_FILE_MAX + 1)
        finally:
            os.close(fd)
    except FileNotFoundError:
        raise TokenError("the token file does not exist") from None
    except (OSError, ValueError):
        raise TokenError("the token file cannot be read") from None
    try:
        token = data.decode("utf-8-sig").strip()
    except UnicodeDecodeError:
        token = ""
    if len(data) > TOKEN_FILE_MAX or not TOKEN.fullmatch(token):
        raise TokenError("the token file does not hold a bot token and nothing else")
    return token
