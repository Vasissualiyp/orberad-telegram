"""Telling a linked chat that an agent needs its person, once for each time it does.

A look every few seconds at the fleet. An agent is told of when it has asked, failed, finished or
hit its limit for `delay_s` seconds and still does. One message for each agent: the next one
replaces it, and one that was dealt with elsewhere loses its buttons and keeps its words. What was
already so ten minutes before it was first seen is never told. Nothing is queued: a message is made
from what holds when it is sent.
"""

from __future__ import annotations

from datetime import datetime
from urllib.parse import quote

from orberad_telegram import asking, attach, links, prompts, render
from orberad_telegram.app import App, Req
from orberad_telegram.chat import Reply, Tap
from orberad_telegram.reading import PUSHED, inbox, last_words, state_rows

STALE_S = 600
NEW_MAX, NEW_WINDOW = 20, 600
EDITS_PER_MIN = 20
DELETE_WITHIN_S = 47 * 3600
BODY_MAX = 600


def kind_of(card) -> str:
    """What `card` should be told as, "" when not at all."""
    if not card.main or card.host_stale or card.mark or card.state == "dead":
        return ""
    if card.state == "needs_permission":
        return "permission"
    if card.state == "waiting_input":
        return "question"
    if card.state in ("error", "limited"):
        return card.state
    if card.state == "done" and card.unseen and not card.background and card.word == "done":
        return "done"
    return ""


def since_s(card) -> float:
    try:
        return datetime.fromisoformat(card.state_since).timestamp()
    except (TypeError, ValueError):
        return 0.0


def page_row(app: App, ref: str) -> list:
    """[[Open page]] when the config says where the web page is; the address is no name or state."""
    if not app.settings.web_url or app.voice.names_only:
        return []
    host, _, key = ref.partition("/")
    url = f"{app.settings.web_url}/app/agents/{quote(host, safe='')}/{quote(key, safe='')}"
    return [[("Open page", {"url": url})]]


def message(app: App, card, kind: str) -> Reply:
    """A notification that is no prompt."""
    lines = [render.head(card, app.now())]
    if kind == "done":
        lines.append(app.voice.line(render.topic(card), 200))
        if not app.voice.names_only:
            lines.append(app.voice.block(last_words(app, card), BODY_MAX))
    else:  # what stopped it; its last answer would say nothing about that
        lines.append(app.voice.block(render.call(card.attention), BODY_MAX))
        if card.limit and card.limit.reset_at and kind == "limited":
            lines.append(f"The limit ends {render.when(card.limit.reset_at, app.now())}.")
    text = "\n".join(line for line in lines if line)
    return Reply(text, [*state_rows(card), *page_row(app, card.ref)])


class Notifier:
    def __init__(self, app: App) -> None:
        self.app = app
        self._first: dict[tuple, bool] = {}  # (ref, since) -> old when first seen
        self._skip: set[tuple] = set()  # (chat, ref, since) told in another way
        self._new: dict[str, list] = {}  # chat -> times of new notifications
        self._edits: dict[str, list] = {}
        self._over: dict[str, tuple] = {}  # chat -> (message id, how many) beyond the cap

    def tick(self) -> None:
        app = self.app
        chats = [ln for ln in app.links.all() if not app.links.blocked(ln.device)]
        if not chats:
            return
        cards = {c.ref: c for c in app.fleet.snapshot().cards}
        now = app.now()
        for card in cards.values():
            self._first.setdefault((card.ref, card.state_since), now - since_s(card) > STALE_S)
        self._first = {
            k: v
            for k, v in self._first.items()
            if k[0] in cards and cards[k[0]].state_since == k[1]
        }
        self._skip = {s for s in self._skip if s[1:] in self._first}
        for link in chats:
            try:
                self._chat(link, cards, now)
            except Exception as error:  # one chat must not stop the others
                app.log.warning("telegram: a chat was not told: %s", type(error).__name__)

    # -- what was told before ------------------------------------------------------------------

    def _open(self, chat: str) -> list:
        entries = self.app.told.entries(chat)
        return [e for e in entries if e.get("kind") in links.KINDS and not e.get("closed")]

    def _may_edit(self, chat: str, now: float) -> bool:
        window = [t for t in self._edits.get(chat, []) if now - t < 60]
        self._edits[chat] = window
        if len(window) >= EDITS_PER_MIN:
            return False
        window.append(now)
        return True

    def _follow(self, link, entry: dict, card, now: float) -> None:
        app, mid = self.app, entry["mid"]
        if card is not None and card.host_stale:
            return
        same = card is not None and card.state_since == entry.get("since")
        kind = kind_of(card) if same else ""
        if kind == entry["kind"]:
            self._refresh(link, entry, card, now)
            return
        if not self._may_edit(link.device, now):
            return
        if not app.told.close(link.device, mid):
            return  # it was answered in this chat meanwhile
        if entry["kind"] in prompts.PROMPT_KINDS:
            prompts.finish(app, link, mid, "Handled elsewhere")
        else:  # the agent's last words stay in the chat
            app.chat.buttons(link, mid)

    def _refresh(self, link, entry: dict, card, now: float) -> None:
        """The same episode, with other words: the same message changes."""
        app, mid, kind = self.app, entry["mid"], entry["kind"]
        flow = None
        if kind in prompts.PROMPT_KINDS:
            prompt = app.channel().prompt(card.ref)
            if prompt is None:
                return
            stamp = prompt.digest
        else:
            stamp = f"{card.title}\0{card.attention}\0{card.label}"
        key = f"stamp:{mid}"
        known = app.memory.get(link.device, key)
        app.memory.set(link.device, key, stamp, 2 * 86400)
        if known is None or known == stamp or not self._may_edit(link.device, now):
            return
        if kind in prompts.PROMPT_KINDS:
            reply, flow = asking.view(app, link, prompt)
            prompts.keep_body(app, link, mid, reply.html)
            reply = Reply(reply.html, [*(reply.rows or []), *page_row(app, card.ref)])
        else:
            reply = message(app, card, kind)
        app.chat.edit(link, mid, reply.html, reply.rows)
        if flow:
            app.memory.set(link.device, f"flow:{mid}", flow, prompts.FLOW_TTL)

    # -- what is new -----------------------------------------------------------------------------

    def _due(self, link, cards: dict, now: float, prefs: dict) -> list:
        """(card, kind) of every agent this chat has not been told of and should be."""
        app, chat = self.app, link.device
        told = {
            (e["ref"], e.get("since"))
            for e in app.told.entries(chat)
            if e.get("kind") in (*links.KINDS, PUSHED)
        }
        out = []
        for card in cards.values():
            kind = kind_of(card)
            episode = (card.ref, card.state_since)
            if not kind or not prefs["kinds"][kind] or episode in told:
                continue
            if self._first.get(episode, True) or now - since_s(card) < app.settings.delay_s:
                continue
            if (chat, *episode) in self._skip or attach.current(app, chat) == card.ref:
                continue
            out.append((card, kind))
        return out

    def _chat(self, link, cards: dict, now: float) -> None:
        app, chat = self.app, link.device
        for entry in self._open(chat):
            self._follow(link, entry, cards.get(entry["ref"]), now)
        prefs = app.links.prefs(chat)
        if links.silent(prefs, now):
            app.memory.set(chat, "silent", True, 8 * 86400)
            return
        due = self._due(link, cards, now, prefs)
        if app.memory.pop(chat, "silent"):
            self._after_silence(link, cards, due, prefs)
            return
        window = [t for t in self._new.get(chat, []) if now - t < NEW_WINDOW]
        self._new[chat] = window
        for number, (card, kind) in enumerate(due):
            if len(window) >= NEW_MAX:
                self._beyond(link, len(due) - number)
                return
            if self._tell(link, card, kind):
                window.append(now)
        self._over.pop(chat, None)

    def _after_silence(self, link, cards: dict, due: list, prefs: dict) -> None:
        """One message for all that waited, not one each; none when nothing the chat is told of."""
        app = self.app
        self._skip.update((link.device, c.ref, c.state_since) for c, _ in due)
        if any(prefs["kinds"].get(kind_of(c)) for c in cards.values()):
            app.chat.reply(link, inbox(Req(app, None)))

    def _beyond(self, link, more: int) -> None:
        app, chat = self.app, link.device
        old = self._over.get(chat)
        text = f"{render.number(more, 'more ')} {'needs' if more == 1 else 'need'} you."
        if old and old[1] == more:
            return
        rows = [[Tap("Inbox", "inbox", {"offset": 0})]]
        if old:
            app.chat.edit(link, old[0], text, rows)
            self._over[chat] = (old[0], more)
        elif mid := app.chat.send(link, text, rows):
            self._over[chat] = (mid, more)

    def _replace(self, link, ref: str, new: int) -> None:
        """The agent's earlier notification goes once `new` has arrived, or its buttons do."""
        app, chat = self.app, link.device
        for entry in app.told.entries(chat):
            mid = entry["mid"]
            if entry["ref"] != ref or entry.get("kind") not in links.KINDS or entry.get("gone"):
                continue
            if mid == new:
                continue
            app.memory.pop(chat, f"flow:{mid}")
            young = app.now() - float(entry.get("at") or 0) < DELETE_WITHIN_S
            if not (young and app.chat.delete(link, mid)):
                app.chat.buttons(link, mid)
            app.told.gone(chat, mid)

    def _tell(self, link, card, kind: str) -> bool:
        app = self.app
        if kind in prompts.PROMPT_KINDS:
            prompt = app.channel().prompt(card.ref)
            if prompt is None or prompt.since != card.state_since:
                return False
            mid = prompts.send(app, link, prompt, page_row(app, card.ref))
            if mid is not None:
                self._replace(link, card.ref, mid)
            return mid is not None
        mid = app.chat.reply(link, message(app, card, kind))
        if mid is None:
            return False
        self._replace(link, card.ref, mid)
        app.told.add(
            link.device, mid, ref=card.ref, since=card.state_since, kind=kind, at=app.now()
        )
        return True
