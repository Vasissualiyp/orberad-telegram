"""`orberad doctor`: whether the bot can run. No request leaves the computer."""

from __future__ import annotations

from orberad_telegram.app import App
from orberad_telegram.config import TokenError, read_token


def _result(status: str, detail: str, fix: str = "") -> dict:
    return {"status": status, "detail": detail, "fix": fix}


def check(app: App | None) -> dict:
    if app is None or not app.settings.enabled:
        return _result("ok", "off")
    if not app.settings.api_base:
        return _result("fail", "api_base is not https", "remove api_base from [plugins.telegram]")
    try:
        read_token(app.settings.token_file)
    except TokenError as error:
        return _result("fail", str(error), "set token_file in [plugins.telegram]; chmod 600 it")
    state = app.status.snapshot()
    if state["state"] in ("bad_token", "conflict", "offline", "no_token"):
        return _result("warn", state["text"], "see orberad telegram status")
    return _result("ok", "the token file is in order")
