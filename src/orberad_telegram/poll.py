"""The one loop that asks Telegram for updates.

Only one process of this computer polls (a lock file). The offset is stored before an update is
handled, so nothing runs twice. Whatever waited while nobody polled is the backlog: taps in it
never act.
"""

from __future__ import annotations

import contextlib
import fcntl
import logging
import os
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path

from orberad.kernel.store import JsonStore

from orberad_telegram import update as updates
from orberad_telegram.botapi import Bot, BotError
from orberad_telegram.config import TokenError
from orberad_telegram.status import Status

LOCK_EVERY_S = 15
POLL_S = 10
GAP_S = 60  # without a successful poll for this long, what arrives is backlog
BACKOFF_S = (1, 2, 4, 8, 16, 32, 60)
TOKEN_EVERY_S = 30
CONFLICT_S = 60
BAD_TOKEN_S = 300


@contextlib.contextmanager
def locked(path: Path) -> Iterator[bool]:
    """Whether this process got the file for itself; held until the block ends."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


def held(path: Path) -> bool:
    """Whether some process runs the bot now."""
    if not path.exists():
        return False
    with locked(path) as free:
        return not free


class Poller:
    def __init__(
        self,
        connect: Callable[[], tuple[Bot, dict]],
        handle: Callable[[updates.Update, bool], None],
        *,
        status: Status,
        store: JsonStore,
        lock: Path,
        ready: Callable[[Bot], None] = lambda bot: None,
        monotonic: Callable[[], float] = time.monotonic,
        log: logging.Logger | None = None,
    ) -> None:
        self.connect, self.handle, self.ready = connect, handle, ready
        self.status, self.store, self.lock = status, store, lock
        self.monotonic = monotonic
        self.log = log or logging.getLogger("orberad.telegram")
        self.bot: Bot | None = None
        self._bot_id = 0
        self._offset = 0
        self._failures = 0
        self._polled = None  # when getUpdates last worked
        self._backlog = True

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            with locked(self.lock) as mine:
                if not mine:
                    self.status.set("locked")
                    stop.wait(LOCK_EVERY_S)
                    continue
                self.status.persist = True
                try:
                    while not stop.is_set():
                        if wait := self.step():
                            stop.wait(wait)
                finally:
                    self.status.persist = False

    def step(self) -> float:
        """One request; the seconds to wait before the next one."""
        try:
            if self.bot is None:
                self._start()
            self._poll()
        except TokenError as error:
            self.status.set("no_token", str(error))
            return TOKEN_EVERY_S
        except BotError as error:
            return self._failed(error)
        except Exception as error:
            trace = "".join(traceback.format_tb(error.__traceback__))
            self.log.error("polling failed: %s\n%s", type(error).__name__, trace)
            return self._backoff()
        self._failures = 0
        self.status.flush()
        return 0

    def _backoff(self) -> float:
        self._failures += 1
        return BACKOFF_S[min(self._failures, len(BACKOFF_S)) - 1]

    def _failed(self, error: BotError) -> float:
        if error.status == 409:
            self.status.set("conflict")
            return CONFLICT_S
        if error.status in (401, 404):
            self.status.set("bad_token")
            self.bot = None  # the file may hold another one by then
            return BAD_TOKEN_S
        self.status.set("offline")
        return max(error.retry_after, self._backoff())

    def _start(self) -> None:
        bot, me = self.connect()
        stored = self.store.read()
        offset = stored.get("offset")
        same = stored.get("bot") == me["id"] and isinstance(offset, int)
        self._bot_id, self._offset = me["id"], offset if same else 0
        self.store.write({"bot": self._bot_id, "offset": self._offset})
        self.bot, self._backlog, self._polled = bot, True, None
        self.status.set("starting", bot=str(me.get("username") or ""))
        self.ready(bot)

    def _poll(self) -> None:
        if self._polled is None or self.monotonic() - self._polled >= GAP_S:
            self._backlog = True
        backlog = self._backlog
        found = self.bot.updates(self._offset, 0 if backlog else POLL_S)
        self._polled = self.monotonic()
        self.status.set("polling")
        if backlog and not found:
            self._backlog = False
        before = self._offset
        for raw in found:
            self._one(raw, backlog)
        if found and self._offset == before:  # asking again at once would bring the same
            raise BotError("getUpdates", 200, "no update that can be used")

    def _one(self, raw: object, backlog: bool) -> None:
        number = raw.get("update_id") if isinstance(raw, dict) else None
        if not isinstance(number, int) or number < self._offset:
            return
        self._offset = number + 1
        self.store.write({"bot": self._bot_id, "offset": self._offset})
        parsed = updates.parse(raw)
        if parsed is None:
            self.status.ignore()
            return
        try:
            self.handle(parsed, backlog)
        except Exception as error:
            trace = "".join(traceback.format_tb(error.__traceback__))
            self.log.error("an update was not handled: %s\n%s", type(error).__name__, trace)
