"""What the plugin remembers about a chat.

`Memory` is in this process only: sections with a time to live (attachment, pending input, held
text), the tokens behind the buttons, and the callback ids already handled. A restart forgets all
of it, so no button acts afterwards. `Told` is on disk: which message told of which agent.
"""

from __future__ import annotations

import secrets
import threading
from collections.abc import Callable
from typing import Any

from agentctl_core.kernel.store import JsonStore

TOKEN_TTL = 3600
TOKENS_MAX = 2000
SEEN_TTL = 3600
TOLD_MAX = 500


class Memory:
    """Thread safe. `clock` gives seconds that only go forward."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = threading.RLock()
        self._sections: dict[tuple[str, str], tuple[float, Any]] = {}
        self._tokens: dict[str, dict] = {}
        self._seen: dict[str, float] = {}

    # -- per-chat sections ---------------------------------------------------------------------

    def get(self, chat: str, name: str) -> Any:
        with self._lock:
            found = self._sections.get((chat, name))
            if found and found[0] > self._clock():
                return found[1]
            self._sections.pop((chat, name), None)
            return None

    def set(self, chat: str, name: str, value: Any, ttl: float) -> Any:
        with self._lock:
            now = self._clock()
            self._sections = {k: v for k, v in self._sections.items() if v[0] > now}
            self._sections[(chat, name)] = (now + ttl, value)
            return value

    def touch(self, chat: str, name: str, ttl: float) -> bool:
        """Sliding TTL: extend a live section; False if it is absent or expired."""
        with self._lock:
            value = self.get(chat, name)
            if value is None:
                return False
            self.set(chat, name, value, ttl)
            return True

    def pop(self, chat: str, name: str) -> Any:
        """Take a section out: of two callers only one gets it."""
        with self._lock:
            value = self.get(chat, name)
            self._sections.pop((chat, name), None)
            return value

    def forget(self, chat: str) -> None:
        with self._lock:
            for key in [k for k in self._sections if k[0] == chat]:
                del self._sections[key]
            for token in [t for t, rec in self._tokens.items() if rec["chat"] == chat]:
                del self._tokens[token]

    # -- tokens behind buttons -----------------------------------------------------------------

    def new_token(self, verb: str, chat: str, ttl: float = TOKEN_TTL, **fields) -> str:
        with self._lock:
            now = self._clock()
            for old in [t for t, rec in self._tokens.items() if rec["expires"] <= now]:
                del self._tokens[old]
            while len(self._tokens) >= TOKENS_MAX:
                del self._tokens[next(iter(self._tokens))]
            token = secrets.token_urlsafe(12)
            self._tokens[token] = {
                **fields,
                "verb": verb,
                "chat": chat,
                "mid": 0,
                "made": now,
                "expires": now + ttl,
                "used": False,
            }
            return token

    def token(self, token: str, chat: str, mid: int) -> dict | None:
        """The record, only in its own chat on its own message and while it lives."""
        with self._lock:
            rec = self._tokens.get(token)
            if not rec or rec["expires"] <= self._clock():
                return None
            if rec["chat"] != chat or not mid or rec["mid"] != mid:
                return None
            return dict(rec)

    def bind(self, token: str, mid: int) -> None:
        with self._lock:
            if token in self._tokens:
                self._tokens[token]["mid"] = mid

    def use(self, token: str) -> bool:
        """One-shot guard: True the first time, False afterwards (or if unknown)."""
        with self._lock:
            rec = self._tokens.get(token)
            if not rec or rec["used"] or rec["expires"] <= self._clock():
                return False
            rec["used"] = True
            return True

    def revoke(self, chat: str, mid: int) -> None:
        """The buttons of this message are gone: so are their tokens."""
        with self._lock:
            gone = [
                t for t, rec in self._tokens.items() if rec["chat"] == chat and rec["mid"] == mid
            ]
            for token in gone:
                del self._tokens[token]

    # -- callback dedupe -----------------------------------------------------------------------

    def seen_callback(self, callback_id: str) -> bool:
        """True if this callback id was seen in the last hour; records it otherwise."""
        with self._lock:
            now = self._clock()
            self._seen = {k: t for k, t in self._seen.items() if now - t < SEEN_TTL}
            if callback_id in self._seen:
                return True
            self._seen[callback_id] = now
            return False


class Told:
    """chat (a device id) -> [{"mid", "ref", "since", "kind", "at"}], the newest 500: which
    message is about which agent, and no text of either."""

    def __init__(self, store: JsonStore) -> None:
        self._store = store

    def entries(self, chat: str) -> list[dict]:
        found = self._store.read().get(chat)
        if not isinstance(found, list):
            return []
        return [
            e
            for e in found
            if isinstance(e, dict)
            and isinstance(e.get("mid"), int)
            and isinstance(e.get("ref"), str)
        ]

    def add(self, chat: str, mid: int, *, ref: str, since: str, kind: str, at: float = 0.0) -> None:
        entry = {"mid": mid, "ref": ref, "since": since, "kind": kind, "at": at}

        def put(data: dict) -> dict:
            old = data.get(chat) if isinstance(data.get(chat), list) else []
            kept = [e for e in old if isinstance(e, dict) and e.get("mid") != mid]
            data[chat] = [*kept, entry][-TOLD_MAX:]
            return data

        self._store.update(put)

    def close_ref(self, chat: str, ref: str) -> None:
        """The person of this chat dealt with this agent here: its notes stay as they are. A
        prompt is over only when it was answered."""
        for entry in self.entries(chat):
            if entry["ref"] == ref and entry.get("kind") in ("done", "error", "limited"):
                self.close(chat, entry["mid"])

    def close(self, chat: str, mid: int) -> bool:
        """This message is answered or edited for the last time; whether it was open until now."""
        opened = []

        def put(data: dict) -> dict:
            for entry in data.get(chat) if isinstance(data.get(chat), list) else []:
                if isinstance(entry, dict) and entry.get("mid") == mid and not entry.get("closed"):
                    entry["closed"] = True
                    opened.append(mid)
            return data

        self._store.update(put)
        return bool(opened)

    def gone(self, chat: str, mid: int) -> None:
        """This notification was deleted or replaced."""

        def put(data: dict) -> dict:
            for entry in data.get(chat) if isinstance(data.get(chat), list) else []:
                if isinstance(entry, dict) and entry.get("mid") == mid:
                    entry.update(closed=True, gone=True)
            return data

        self._store.update(put)

    def by_mid(self, chat: str, mid: int) -> dict | None:
        return next((e for e in reversed(self.entries(chat)) if e["mid"] == mid), None)

    def forget(self, chat: str) -> None:
        def drop(data: dict) -> dict:
            data.pop(chat, None)
            return data

        self._store.update(drop)
