"""What the bot is doing, in memory and, for the process that runs it, in status.json."""

from __future__ import annotations

import threading
from collections.abc import Callable

from agentctl_core.kernel.clock import iso
from agentctl_core.kernel.store import JsonStore

TEXTS = {
    "off": "The plugin is off.",
    "no_token": "There is no usable token.",
    "bad_token": "Telegram does not accept the token.",
    "starting": "Starting.",
    "polling": "Running.",
    "offline": "Telegram cannot be reached.",
    "conflict": "Another program uses this bot, or it has a webhook. Use a bot of its own.",
    "stopped": "The web server is not running.",
    "locked": "Another web server of this computer runs the bot. This one waits.",
}


class Status:
    """`persist` is turned on by the one process that holds the poll lock."""

    def __init__(self, store: JsonStore, now: Callable[[], float]) -> None:
        self._store, self._now = store, now
        self._lock = threading.Lock()
        self.persist = False
        self._data = {"state": "starting", "text": TEXTS["starting"], "bot": "", "ignored": 0}
        self._data["at"] = iso(now())
        self._dirty = False

    def set(self, state: str, detail: str = "", bot: str | None = None) -> None:
        text = f"{TEXTS[state]} {detail}".strip() if detail else TEXTS[state]
        with self._lock:
            new = {"state": state, "text": text}
            if bot is not None:
                new["bot"] = bot
            if any(self._data.get(k) != v for k, v in new.items()):
                self._data.update(new, at=iso(self._now()))
                self._dirty = True
        self.flush()

    def ignore(self) -> None:
        """One more message of someone who is not linked."""
        with self._lock:
            self._data["ignored"] += 1
            self._dirty = True

    def flush(self) -> None:
        with self._lock:
            if not (self.persist and self._dirty):
                return
            self._dirty = False
            data = dict(self._data)
        self._store.write(data)

    def snapshot(self) -> dict:
        """The state of the process that runs the bot: this one's, else what it wrote."""
        with self._lock:
            mine = dict(self._data)
        if self.persist:
            return mine
        found = self._store.read()
        if isinstance(found.get("state"), str) and mine["state"] != "locked":
            return {k: found.get(k, mine[k]) for k in mine}
        return mine
