"""Writing to a linked chat: messages, their buttons and the tokens behind those.

A button that acts is a `Tap`. Its token is made here, bound to the chat and, once Telegram names
it, to the message. Whenever the buttons of a message change, its earlier tokens die. Nothing
here raises for a request that failed.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from orberad_telegram import say
from orberad_telegram.botapi import Bot, BotError
from orberad_telegram.links import Link, Links
from orberad_telegram.state import TOKEN_TTL, Memory


@dataclass(frozen=True)
class Tap:
    """A button that runs `verb` once, in this chat, on this message."""

    label: str
    verb: str
    fields: dict = field(default_factory=dict)
    ttl: float = TOKEN_TTL


@dataclass(frozen=True)
class Reply:
    """A message: HTML made with `say`, and rows of Tap, (label, data) or (label, {"url"})."""

    html: str
    rows: list | None = None


class Chat:
    def __init__(self, bot: Bot, links: Links, memory: Memory, log: logging.Logger) -> None:
        self.bot, self.links, self.memory, self.log = bot, links, memory, log

    def _rows(self, link: Link, rows) -> tuple[list, list[str]]:
        """(rows for the Bot API, the tokens made for them)."""
        tokens, out = [], []
        for row in rows or []:
            built = []
            for button in row:
                if isinstance(button, Tap):
                    token = self.memory.new_token(
                        button.verb, link.device, button.ttl, **button.fields
                    )
                    tokens.append(token)
                    built.append((say.label(button.label), f"v1|t|{token}"))
                else:
                    built.append((say.label(button[0]), button[1]))
            out.append(built)
        return out, tokens

    def _failed(self, link: Link, error: BotError) -> None:
        if error.status == 403:  # the person blocked the bot: nothing until they write again
            self.links.set_blocked(link.device, True)
        elif error.status:
            self.log.warning("a request to Telegram was refused: %s", error)

    def send(self, link: Link, html: str, rows=None, *, photo: bytes | None = None) -> int | None:
        """The message id, or None when nothing arrived."""
        built, tokens = self._rows(link, rows)
        for attempt in (built, _without_urls(built)):
            try:
                if photo is None:
                    mid = self.bot.send(link, html, attempt)
                else:
                    mid = self.bot.send_photo(link, photo, html, attempt)
            except BotError as error:
                if error.status == 400 and attempt != _without_urls(attempt):
                    continue  # an address Telegram does not take: once more without it
                self._failed(link, error)
                return None
            for token in tokens:
                self.memory.bind(token, mid)
            return mid
        return None

    def reply(self, link: Link, reply: Reply | str) -> int | None:
        if isinstance(reply, str):
            reply = Reply(reply)
        return self.send(link, reply.html, reply.rows)

    def edit(self, link: Link, mid: int, html: str, rows=None) -> bool:
        """True when the message now reads `html` with these buttons."""
        self.memory.revoke(link.device, mid)
        built, tokens = self._rows(link, rows)
        for token in tokens:
            self.memory.bind(token, mid)
        for attempt in (built, _without_urls(built)):
            try:
                self.bot.edit(link, mid, html, attempt)
                return True
            except BotError as error:
                if error.status == 400 and attempt != _without_urls(attempt):
                    continue
                self._failed(link, error)
                return False
        return False

    def buttons(self, link: Link, mid: int, rows=None) -> None:
        """Replace the buttons of a message; none: take them away."""
        self.memory.revoke(link.device, mid)
        built, tokens = self._rows(link, rows)
        for token in tokens:
            self.memory.bind(token, mid)
        try:
            self.bot.edit_buttons(link, mid, built)
        except BotError as error:
            self._failed(link, error)

    def delete(self, link: Link, mid: int) -> bool:
        self.memory.revoke(link.device, mid)
        return self.bot.delete(link, mid)


def _without_urls(rows: list) -> list:
    kept = [[b for b in row if not isinstance(b[1], dict)] for row in rows]
    return [row for row in kept if row]
