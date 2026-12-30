"""Stand-ins for what core gives the plugin, and a chat wired to the stand-in Bot API.

`FakeChannel` behaves as core's person channel does as far as the plugin relies on it; the tests
against a real server check that core does the same.
"""

from __future__ import annotations

import itertools
import logging
from dataclasses import dataclass, field

from orberad.auth.channels import PromptChanged
from orberad.kernel.errors import NotFound, Refused

from fake_bot_api import ALICE, BOB, BOT_ID
from orberad_telegram.botapi import Bot
from orberad_telegram.chat import Chat
from orberad_telegram.links import Link, Links
from orberad_telegram.state import Memory


@dataclass
class Device:
    id: str
    name: str
    subject: str
    x: dict = field(default_factory=dict)
    created: str = "2030-05-01T08:00:00+00:00"
    last_seen: str = "2030-05-01T08:00:00+00:00"


class FakeChannel:
    def __init__(self):
        self.devices: dict[str, Device] = {}
        self.codes: dict[str, bool] = {}  # code -> may answer
        self.seen_calls: list[str] = []
        self.allowed = True
        self.prompts: dict = {}  # ref -> Prompt
        self.answers: list[dict] = []  # what was accepted
        self.asked: list[dict] = []  # every try
        self.raises: Exception | None = None
        self._ids = itertools.count(1)

    def add(self, user: int, *, answers: bool = True, bot: int = BOT_ID) -> str:
        device = f"d{next(self._ids)}"
        x = {"answers": answers}
        self.devices[device] = Device(device, "Telegram demo", f"{bot}:{user}", x)
        return device

    def waiting(self):
        return bool(self.codes)

    def redeem(self, code, subject, name):
        answers = self.codes.pop(code, None)
        if answers is None:
            return None
        bot, user = subject.split(":")
        device = self.add(int(user), answers=answers, bot=int(bot))
        self.devices[device].name = name
        return self.devices[device]

    def links(self):
        return tuple(self.devices.values())

    def seen(self, device_id, subject):
        self.seen_calls.append(device_id)
        found = self.devices.get(device_id)
        return found if found and found.subject == subject else None

    def linked(self, device_id, subject):
        found = self.devices.get(device_id)
        return bool(found and found.subject == subject)

    def unlink(self, device_id):
        if self.devices.pop(device_id, None) is None:
            raise NotFound("no such linked chat")

    def prompt(self, ref):
        return self.prompts.get(ref)

    def answer(
        self, device_id, subject, ref, *, shown, expect_since, choice=None, label="", parts=()
    ):
        given = {"device": device_id, "subject": subject, "ref": ref, "shown": shown}
        given |= {"since": expect_since, "choice": choice, "label": label, "parts": list(parts)}
        self.asked.append(given)
        if why := self.may_answer(device_id):
            raise Refused("human_only", why)
        if self.raises:
            raise self.raises
        now = self.prompts.get(ref)
        if now is None or (now.digest, now.since) != (shown, expect_since):
            raise PromptChanged("the prompt changed", now)
        self.answers.append(given)
        del self.prompts[ref]

    def may_answer(self, device_id):
        if not self.allowed:
            return "the config does not list this channel in [agents] answer_from"
        found = self.devices.get(device_id)
        if found is None:
            return "this chat is not linked"
        if not found.x.get("answers"):
            return "this chat was linked from the command line, so it cannot answer"
        return ""


class Clock:
    """Wall time and monotonic time that move only when told."""

    def __init__(self, start: float = 1_904_000_000.0):
        self.time = start

    def now(self):
        return self.time

    def sleep(self, seconds):
        self.time += seconds

    def tick(self, seconds):
        self.time += seconds


class Store:
    """A JsonStore held in memory."""

    def __init__(self, data: dict | None = None):
        self.data = data or {}
        self.writes = 0

    def read(self):
        return dict(self.data)

    def update(self, fn):
        self.write(fn(dict(self.data)))
        return self.data

    def write(self, data):
        self.writes += 1
        self.data = dict(data)


class World:
    """alice (and bob) linked, a real client against the stand-in, time that stands still."""

    def __init__(self, api, *, link=("alice",)):
        self.api, self.clock, self.channel = api, Clock(), FakeChannel()
        self.memory = Memory(self.clock.now)
        self.chats = Store()
        self.links = Links(lambda: self.channel, self.chats, lambda: BOT_ID)
        users = {"alice": ALICE, "bob": BOB}
        self.link = {n: Link(self.channel.add(users[n]), users[n], BOT_ID) for n in link}
        self.bot = Bot(
            api.token,
            api.url,
            resolve=self.links.target,
            monotonic=self.clock.now,
            sleep=self.clock.sleep,
        )
        self.chat = Chat(self.bot, self.links, self.memory, logging.getLogger("orberad.telegram"))

    @property
    def alice(self):
        return self.api.alice
