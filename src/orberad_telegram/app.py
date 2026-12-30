"""The parts of the running bot, put together.

Made in `register`, which may not have lasting effects: nothing here reads the token, opens a
socket or writes a file until a worker or a command asks.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from orberad_telegram.botapi import Bot
from orberad_telegram.chat import Chat
from orberad_telegram.config import Settings, read_token
from orberad_telegram.fleet import Fleet
from orberad_telegram.inbound import Ctx, Inbound
from orberad_telegram.links import Links
from orberad_telegram.say import Voice
from orberad_telegram.state import Memory, Told
from orberad_telegram.status import Status


@dataclass
class Req:
    """What a command or button handler gets."""

    app: App
    ctx: Ctx
    arg: str = ""  # what followed the command
    values: dict = field(default_factory=dict)  # the answers of a menu flow
    dry: bool = False  # say what would be done, do nothing

    @property
    def link(self):
        return self.ctx.link


class App:
    """`channel()` and `backend()` are core's, asked for when used."""

    def __init__(
        self,
        settings: Settings,
        *,
        store: Callable[[str], Any],
        lock: Path,
        channel: Callable[[], Any],
        backend: Callable[[], Any],
        service: Callable[[str, str], Any] = lambda name, want: None,
        now: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        log: logging.Logger | None = None,
    ) -> None:
        self.settings, self.lock, self.service = settings, lock, service
        self.now, self.monotonic = now, monotonic
        self.log = log or logging.getLogger("orberad.telegram")
        self.voice = Voice(settings.names_only)
        self.memory = Memory(monotonic)
        self.chats, self.poll_store = store("chats"), store("poll")
        self.told = Told(store("told"))
        self.status = Status(store("status"), now)
        self.links = Links(channel, self.chats, self.bot_id)
        self.channel = channel
        self.fleet = Fleet(backend)
        self.stop = threading.Event()
        self.username = ""
        self._bot_id = 0
        self._connecting = threading.Lock()
        self.bot: Bot | None = None
        self.chat: Chat | None = None
        self.inbound: Inbound | None = None

    def spawn(self, target, *args) -> None:
        """Run `target` beside the loop that asks for updates."""
        from orberad_telegram.shot import start_thread

        start_thread(target, *args)

    def bot_id(self) -> int:
        """Of the bot that runs here, else of the one that ran last."""
        if self._bot_id:
            return self._bot_id
        found = self.poll_store.read().get("bot")
        return found if isinstance(found, int) else 0

    def connect(self) -> tuple[Bot, dict]:
        """A client for the token in the file, and who it is. TokenError, BotError."""
        if not self.settings.api_base:
            from orberad_telegram.config import TokenError

            raise TokenError("api_base must be https, or http to this computer")
        token = read_token(self.settings.token_file)
        bot = Bot(
            token,
            self.settings.api_base,
            resolve=self.links.target,
            stop=self.stop,
            log=self.log,
        )
        me = bot.me()
        with self._connecting:
            self._bot_id, self.username = me["id"], str(me.get("username") or "")
            self.use(bot)
        return bot, me

    def use(self, bot: Bot) -> None:
        """Write through this client from now on."""
        from orberad_telegram import wiring

        self.bot = bot
        self.chat = Chat(bot, self.links, self.memory, self.log)
        self.inbound = wiring.inbound(self)

    def set_bot_id(self, bot_id: int) -> None:
        self._bot_id = bot_id
