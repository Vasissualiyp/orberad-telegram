"""The web routes of the plugin's page. None of them sends a text the caller chooses."""

from __future__ import annotations

from collections.abc import Callable

from agentctl_core.web.http import Response

from actl_telegram import links as linksmod
from actl_telegram.app import App

CHANNEL = "telegram.chat"
TEST_TEXT = "A test message from your agentctl. Notifications arrive in this chat."


def bound(handler: Callable, app: Callable[[], App]) -> Callable:
    return lambda request: handler(app(), request)


def _bad(text: str) -> Response:
    return Response.error(400, text, "bad_request")


def _chats(app: App) -> list[dict]:
    channel = app.channel()
    devices = {d.id: d for d in channel.links()}
    out = []
    for link in app.links.all():
        device = devices.get(link.device)
        if device is None:
            continue
        why = channel.may_answer(link.device)
        out.append(
            {
                "device": link.device,
                "name": device.name,
                "since": device.created,
                "last_seen": device.last_seen,
                "answers": not why,
                "why": why,
                "blocked": app.links.blocked(link.device),
                "prefs": app.links.prefs(link.device),
            }
        )
    return out


def status(app: App, request) -> dict:
    settings = app.settings
    found = app.status.snapshot()
    if not settings.enabled:
        found = {**found, "state": "off", "text": "The plugin is off."}
    allowed = CHANNEL in (request.app.config.get("agents.answer_from") or [])
    why = "" if allowed else "[agents] answer_from in config.toml does not list telegram.chat"
    return {
        "enabled": settings.enabled,
        "state": found["state"],
        "text": found["text"],
        "bot": found["bot"],
        "names_only": settings.names_only,
        "pictures": bool(settings.browser),
        "web_url": settings.web_url,
        "answers": {"allowed": allowed, "why": why},
        "chats": _chats(app),
        "ignored": found["ignored"],
    }


def _link(app: App, request):
    """(link, None) of the device the body names, else (None, the error)."""
    body = request.json if isinstance(request.json, dict) else {}
    device = body.get("device")
    for link in app.links.all():
        if link.device == device:
            return link, None
    return None, Response.error(404, "no such linked chat", "not_found")


def _changes(body: dict) -> dict | str:
    """The preference changes a request asks for, or why they are refused."""
    changes: dict = {}
    if "kinds" in body:
        kinds = body["kinds"]
        known = isinstance(kinds, dict) and all(
            k in linksmod.KINDS and isinstance(v, bool) for k, v in kinds.items()
        )
        if not known:
            return "kinds maps each kind to true or false"
        changes["kinds"] = dict(kinds)
    for name, shape in (
        ("quiet", 'quiet is ["HH:MM", "HH:MM"] or null'),
        ("muted_until", "muted_until is a time with its zone, or null"),
    ):
        if name in body:
            value = body[name]
            if value is not None and linksmod.clean_prefs({name: value})[name] is None:
                return shape
            changes[name] = value
    return changes


def prefs(app: App, request):
    link, error = _link(app, request)
    if error:
        return error
    changes = _changes(request.json)
    if isinstance(changes, str):
        return _bad(changes)
    return {"device": link.device, "prefs": app.links.set_prefs(link.device, **changes)}


def test(app: App, request):
    link, error = _link(app, request)
    if error:
        return error
    if app.chat is None:
        return {"sent": False, "text": "The bot is not running."}
    sent = app.chat.send(link, TEST_TEXT) is not None
    return {"sent": sent, "text": "Sent." if sent else "Telegram did not take the message."}


def unlink(app: App, request):
    link, error = _link(app, request)
    if error:
        return error
    app.links.unlink(link)
    app.memory.forget(link.device)
    app.told.forget(link.device)
    return {"ok": True}
