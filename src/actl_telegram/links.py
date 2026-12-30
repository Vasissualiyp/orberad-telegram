"""Which chats are linked, and what each asked to be told.

Core's channel is the only source of truth: a link is a device of this channel whose subject is
"<bot id>:<user id>". `chats.json` holds preferences only; changing it links nobody and moves no
link to another chat.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from agentctl_core.kernel.errors import NotFound
from agentctl_core.kernel.store import JsonStore

from actl_telegram import say

KINDS = ("permission", "question", "error", "done", "limited")
DEFAULT_KINDS = {kind: kind != "limited" for kind in KINDS}


@dataclass(frozen=True)
class Link:
    device: str
    user: int  # also the id of the private chat
    bot: int

    @property
    def subject(self) -> str:
        return f"{self.bot}:{self.user}"


def clean_prefs(raw: object) -> dict[str, Any]:
    """{"kinds": {kind: bool}, "quiet": [from, to] | None, "muted_until": iso | None}."""
    raw = raw if isinstance(raw, dict) else {}
    kinds = raw.get("kinds") if isinstance(raw.get("kinds"), dict) else {}
    quiet = raw.get("quiet")
    until = raw.get("muted_until")
    return {
        "kinds": {
            k: kinds[k] if isinstance(kinds.get(k), bool) else DEFAULT_KINDS[k] for k in KINDS
        },
        "quiet": list(quiet) if _is_quiet(quiet) else None,
        "muted_until": until if _moment(until) is not None else None,
    }


def _clock_time(text: object) -> int | None:
    """Minutes after midnight of "HH:MM"."""
    if not isinstance(text, str) or len(text) != 5 or text[2] != ":":
        return None
    hours, minutes = text[:2], text[3:]
    if not (hours + minutes).isdecimal() or int(hours) > 23 or int(minutes) > 59:
        return None
    return int(hours) * 60 + int(minutes)


def _is_quiet(value: object) -> bool:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return False
    start, end = _clock_time(value[0]), _clock_time(value[1])
    return start is not None and end is not None and start != end


def _moment(text: object) -> float | None:
    if not isinstance(text, str):
        return None
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed.timestamp() if parsed.tzinfo else None


def silent(prefs: dict, now: float) -> bool:
    """Muted until later than `now`, or inside the quiet hours of this computer's time zone."""
    until = _moment(prefs.get("muted_until"))
    if until is not None and until > now:
        return True
    quiet = prefs.get("quiet")
    if not _is_quiet(quiet):
        return False
    start, end = _clock_time(quiet[0]), _clock_time(quiet[1])
    local = datetime.fromtimestamp(now).astimezone()
    minute = local.hour * 60 + local.minute
    return start <= minute < end if start < end else minute >= start or minute < end


class Links:
    """`channel()` gives core's handle, and is asked only when it is used."""

    def __init__(self, channel: Callable[[], Any], store: JsonStore, bot_id: Callable[[], int]):
        self._channel, self._store, self._bot_id = channel, store, bot_id

    def _link(self, device) -> Link | None:
        bot, _, user = str(device.subject).partition(":")
        if bot != str(self._bot_id()) or not user.isdecimal():
            return None
        return Link(device.id, int(user), int(bot))

    def all(self) -> list[Link]:
        """The links of the bot in use."""
        if not self._bot_id():
            return []
        return [link for d in self._channel().links() if (link := self._link(d))]

    def of(self, user_id: int) -> Link | None:
        """The link of the person who writes, kept from going idle; None: a stranger."""
        for link in self.all():
            if link.user == user_id and self._channel().seen(link.device, link.subject):
                return link
        return None

    def target(self, link: Link) -> int | None:
        """The chat to send to, or None when the link no longer holds."""
        if link.bot != self._bot_id():
            return None
        return link.user if self._channel().linked(link.device, link.subject) else None

    def waiting(self) -> bool:
        return bool(self._channel().waiting())

    def redeem(self, code: str, user_id: int, name: str) -> Link | None:
        """Link the chat of this user when the code serves; an older link of it ends."""
        bot = self._bot_id()
        if not bot:
            return None
        subject = f"{bot}:{user_id}"
        title = f"Telegram {say.one_line(name)}".strip()[:40]
        device = self._channel().redeem(code, subject, title)
        if device is None:
            return None
        for old in self.all():
            if old.user == user_id and old.device != device.id:
                self.unlink(old)
        self._store.update(lambda data: {**data, device.id: {"name": title}})
        return Link(device.id, user_id, bot)

    def unlink(self, link: Link) -> None:
        with contextlib.suppress(NotFound):
            self._channel().unlink(link.device)
        self.forget(link.device)

    def forget(self, device: str) -> None:
        def drop(data: dict) -> dict:
            data.pop(device, None)
            return data

        self._store.update(drop)

    # -- preferences ---------------------------------------------------------------------------

    def _entry(self, device: str) -> dict:
        entry = self._store.read().get(device)
        return entry if isinstance(entry, dict) else {}

    def _change(self, device: str, **values) -> None:
        def put(data: dict) -> dict:
            old = data.get(device)
            data[device] = {**(old if isinstance(old, dict) else {}), **values}
            return data

        self._store.update(put)

    def prefs(self, device: str) -> dict[str, Any]:
        return clean_prefs(self._entry(device).get("prefs"))

    def set_prefs(self, device: str, **changes) -> dict[str, Any]:
        """`kinds` (only those named change), `quiet`, `muted_until`."""
        prefs = self.prefs(device)
        prefs["kinds"].update(changes.pop("kinds", None) or {})
        prefs.update(changes)
        prefs = clean_prefs(prefs)
        self._change(device, prefs=prefs)
        return prefs

    def blocked(self, device: str) -> bool:
        return self._entry(device).get("blocked") is True

    def set_blocked(self, device: str, value: bool) -> None:
        if self.blocked(device) != value:
            self._change(device, blocked=value)
