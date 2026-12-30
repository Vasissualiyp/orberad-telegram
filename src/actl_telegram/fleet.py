"""What the bot asks of core's backend, and the only actions it takes.

Every act is a person's text or click passed on: send, seen, continue and start. Nothing here
ends, removes, answers or trusts anything.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from agentctl_core.kernel.errors import ActlError
from agentctl_core.model.types import Actor, StartSpec

ACTOR = Actor("plugin:telegram", human=False, role="owner")


class Fleet:
    """`backend()` gives the service `core.backend`."""

    def __init__(self, backend: Callable[[], Any], actor: Actor = ACTOR) -> None:
        self._backend, self.actor = backend, actor

    def snapshot(self):
        return self._backend().fleet()

    def cards(self, snapshot=None) -> list:
        """The agents a person thinks of: own ones that still have a session, ranked."""
        found = (snapshot or self.snapshot()).cards
        return [c for c in found if c.main and c.state != "dead"]

    def card(self, ref: str):
        """The card of this ref, ended ones included; None when it is gone."""
        return next((c for c in self.snapshot().cards if c.ref == ref), None)

    def find(self, text: str) -> list:
        """Agents called `text`: by name, short id or host/key, case ignored."""
        wanted = text.strip().casefold()
        if not wanted:
            return []
        return [
            c
            for c in self.cards()
            if wanted in ((c.name or "").casefold(), c.sid.casefold(), c.ref.casefold())
        ]

    def turns(self, ref: str, limit: int) -> tuple:
        return self._backend().transcript(ref, limit=limit).turns

    def screen(self, ref: str, lines: int, *, ansi: bool = True):
        return self._backend().screen(ref, lines=lines, ansi=ansi)

    def _act(self, ref: str, action: str, args: dict) -> dict:
        return self._backend().act(ref, action, args, self.actor)

    def send(self, ref: str, text: str, attachments: list | None = None) -> None:
        args: dict = {"text": text}
        if attachments:
            args["attachments"] = attachments
        self._act(ref, "send", args)

    def seen(self, card) -> None:
        """Mark a result as looked at. An agent that moved on keeps its mark, and a mark that
        fails never keeps back what the person asked for."""
        if card.unseen:
            with contextlib.suppress(ActlError):
                self._act(card.ref, "seen", {"expect_since": card.state_since})

    def continue_(self, card) -> None:
        self._act(card.ref, "continue", {"expect_since": card.state_since})

    def upload(self, ref: str, name: str, data: bytes) -> dict:
        """The attachment entry for `send`."""
        done = self._backend().upload(ref, name, iter([data]), len(data), None, self.actor)
        return {"rel": done.rel, "mime": done.mime, "bytes": done.bytes}

    def start_options(self, *, host: str | None = None, kind: str | None = None):
        return self._backend().start_options(host=host, kind=kind)

    def start(self, *, kind: str, cwd: str, prompt: str, host: str | None = None):
        spec = StartSpec(kind=kind, cwd=cwd, actor=self.actor, prompt=prompt, host=host)
        return self._backend().start(spec)
