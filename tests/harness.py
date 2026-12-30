"""The app as a server would build it, with a made-up fleet of two agents."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from agentctl_core.model.fleet import Card, Fleet, HostRef, HostRow
from agentctl_core.model.lifecycle import KindInfo, StartOptions
from agentctl_core.model.turns import PaneText, Turn, TurnPage

from actl_telegram import config
from actl_telegram import update as updates
from actl_telegram.app import App
from actl_telegram.botapi import Bot
from actl_telegram.links import Link
from fake_bot_api import ALICE, BOB, BOT_ID
from fakes import Clock, FakeChannel, Store


def stamp(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, UTC).isoformat()


def card(name: str, state: str = "working", host: str = "box1", *, since: float = 0, **more):
    word = more.pop("word", state)
    return Card(
        ref=f"{host}/{name}",
        host=host,
        key=name,
        sid=f"{name[:3]}123",
        kind="claude",
        state=state,
        word=word,
        state_since=stamp(since),
        name=name,
        **more,
    )


class FakeBackend:
    """What the plugin asks of `core.backend`; `acts` records what it was told to do."""

    def __init__(self):
        self.cards: dict[str, Card] = {}
        self.hosts = (HostRow("box1", local=True), HostRow("box2"))
        self.projects: tuple = ()
        self.said: dict[str, list] = {}
        self.screens: dict[str, str] = {}
        self.acts: list[tuple] = []
        self.started: list = []
        self.uploads: list = []
        self.raises: dict[str, Exception] = {}  # action -> what it raises

    def put(self, *cards):
        for c in cards:
            self.cards[c.ref] = c

    def change(self, ref: str, **fields):
        self.cards[ref] = replace(self.cards[ref], **fields)

    def say(self, ref: str, *texts: str):
        said = self.said.setdefault(ref, [])
        for text in texts:
            n = len(said)
            role = "assistant" if n % 2 else "user"
            said.append(Turn(id=f"t{n}", seq=n, role=role, text=text))

    def fleet(self):
        return Fleet(
            cards=tuple(self.cards.values()),
            rev=1,
            epoch="e",
            hosts=self.hosts,
            projects=self.projects,
        )

    def transcript(self, ref, *, limit=40, **_):
        return TurnPage(turns=tuple(self.said.get(ref, [])[-limit:]), cursor="c")

    def screen(self, ref, *, lines=200, ansi=True, **_):
        text = self.screens.get(ref, "")
        return PaneText(text="\n".join(text.split("\n")[-lines:]), ansi=ansi)

    def act(self, ref, action, args, actor):
        if action in self.raises:
            raise self.raises[action]
        self.acts.append((ref, action, args, actor))
        return {}

    def upload(self, ref, name, chunks, length, mime, actor):
        data = b"".join(chunks)
        self.uploads.append((ref, name, data))

        class Done:
            rel, mime, bytes = f"uploads/{name}", "image/jpeg", len(data)

        return Done

    def start_options(self, *, host=None, kind=None):
        return StartOptions(
            hosts=(HostRef("box1", local=True), HostRef("box2")),
            kinds=(KindInfo("claude", "Claude", default=True), KindInfo("codex", "Codex")),
            projects=(
                {"name": "demo-project", "host": "box1", "path": "/srv/demo", "source": "seen"},
            ),
            recent=({"path": "/srv/demo-tools", "host": "box2", "ts": ""},),
        )

    def start(self, spec):
        if "start" in self.raises:
            raise self.raises["start"]
        self.started.append(spec)

        return card("runner", host=spec.host or "box1", since=1_904_000_000.0)


class AppWorld:
    """alice linked; her messages and taps go through the whole app to the stand-in."""

    def __init__(self, api, tmp_path, *, names_only=False, link=("alice",), service=None, **conf):
        self.api, self.clock = api, Clock()
        self.channel, self.backend = FakeChannel(), FakeBackend()
        self.stores: dict[str, Store] = {}
        settings = config.parse({"enabled": True, "names_only": names_only, **conf}, {})
        self.services = service or {}
        self.app = App(
            settings,
            store=lambda name: self.stores.setdefault(name, Store()),
            lock=tmp_path / "poll.lock",
            channel=lambda: self.channel,
            backend=lambda: self.backend,
            service=lambda name, want: self.services.get(name),
            now=self.clock.now,
            monotonic=self.clock.now,
        )
        self.app.set_bot_id(BOT_ID)
        self.app.username = "actl_demo_bot"
        self.app.spawn = lambda target, *args: target(*args)
        users = {"alice": ALICE, "bob": BOB}
        self.link = {n: Link(self.channel.add(users[n]), users[n], BOT_ID) for n in link}
        bot = Bot(
            api.token,
            api.url,
            resolve=self.app.links.target,
            monotonic=self.clock.now,
            sleep=self.clock.sleep,
        )
        self.app.use(bot)

    @property
    def alice(self):
        return self.api.alice

    @property
    def device(self):
        return self.link["alice"].device

    def agent(self, name: str, state: str = "working", **more):
        """Put an agent in the fleet; it has been in this state for a minute."""
        more.setdefault("since", self.clock.now() - 60)
        made = card(name, state, **more)
        self.backend.put(made)
        return made

    def pump(self, *, late=False):
        found = self.api.get_updates({"offset": 0})
        self.api._updates.clear()
        for raw in found:
            if parsed := updates.parse(raw):
                self.app.inbound.handle(parsed, late)

    def says(self, text="", person=None, *, late=False, **kwargs):
        kwargs.setdefault("date", self.clock.now())
        mid = (person or self.alice).says(text, **kwargs)
        self.pump(late=late)
        return mid

    def taps(self, label, message_id=None, *, person=None, late=False):
        query = (person or self.alice).taps(label, message_id)
        self.pump(late=late)
        return self.api.toasts.get(query, "")

    def last(self) -> str:
        return self.alice.last()["plain"]

    def buttons(self, mid=None) -> list:
        return self.alice.buttons(mid)

    def count(self) -> int:
        return len(self.alice.messages())
