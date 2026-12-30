"""What happens with an update from a chat.

``Inbound.handle(update, late_tap)`` decides who is heard, then runs the steps. Features plug in
without editing this file:

1. ``register(step, fn, priority=0)``: ``fn(ctx) -> Reply | str | None``, run in ``STEPS``
   order (higher priority first within a step; the first answer that is not None claims the
   message, "" sends nothing).
2. ``register_callback(kind, fn(ctx, payload))`` for ``v1|<kind>|..`` buttons, which only read,
   and ``register_verb(verb, fn(ctx, record, token))`` for ``v1|t|<token>`` buttons, whose
   server-side record names the verb. Duplicate callback ids are dropped, a token that is not
   known in this chat on this message runs `dead`, and a callback that no handler answered is
   answered after it returns.

A message older than ten minutes is never acted on; a tap that waited for the bot never is.
"""

from __future__ import annotations

import logging
import re
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass

from orberad.kernel.errors import OrberadError

from orberad_telegram import say
from orberad_telegram.chat import Chat, Reply
from orberad_telegram.links import Link, Links
from orberad_telegram.state import Memory
from orberad_telegram.update import Update

STEPS = ("callback", "pairing", "pending", "attach", "slash", "reply", "address", "rest")
LATE_S = 600
SILENT_S = 86400
RATE_MAX = 40
_CODE = re.compile(r"[A-HJ-NP-Z2-9]{8}", re.I)  # core's codes: no letter or digit to mix up
TOO_FAST = "Too fast, not sent."
FORWARDED = "Forwarded messages are not passed on."
LATE_TAP = "This tap came late. Nothing was done."
DEAD_TAP = "These buttons no longer work."
FAILED = "That did not work."
NOTHING_SENT = "Nothing was sent. Reply to an agent's message, write @name, or /attach."


@dataclass
class Ctx:
    """One update on its way through the steps."""

    update: Update
    link: Link | None
    chat: Chat
    late: bool = False  # a message older than ten minutes
    answered: bool = False

    def toast(self, text: str = "", alert: bool = False) -> None:
        """Answer the tap, once."""
        if not self.answered and self.update.callback_id:
            self.answered = True
            self.chat.bot.answer_callback(self.update.callback_id, text, alert)


def late_note(update: Update) -> str:
    return f"This is from {time.strftime('%H:%M', time.localtime(update.date))}, send it again."


def _code_in(text: str) -> str:
    """The code of `/start CODE`, `/pair CODE` or a bare code, else ""."""
    words = text.split()
    if len(words) == 2 and words[0].split("@")[0] in ("/start", "/pair"):
        words = words[1:]
    elif not words or words[0].startswith("/"):
        return ""
    code = " ".join(words)
    return code if _CODE.fullmatch(code.replace("-", "").replace(" ", "")) else ""


class Inbound:
    def __init__(
        self,
        chat: Chat,
        links: Links,
        memory: Memory,
        *,
        ignored: Callable[[], None],
        now: Callable[[], float] = time.time,
        voice: say.Voice | None = None,
        log: logging.Logger | None = None,
    ) -> None:
        self.chat, self.links, self.memory = chat, links, memory
        self.ignored, self.now = ignored, now
        self.voice = voice or say.Voice(False)
        self.log = log or logging.getLogger("orberad.telegram")
        self.welcome: Callable[[Ctx], Reply | str] = lambda ctx: "This chat is linked. /help"
        self.dead: Callable[[Ctx], None] = lambda ctx: self.chat.buttons(
            ctx.link, ctx.update.message_id
        )
        self._handlers: dict[str, list] = {s: [] for s in STEPS}
        self._callbacks: dict[str, Callable] = {}
        self._verbs: dict[str, Callable] = {}
        self._seq = 0
        self.register("pairing", self._relink)

    def register(self, step: str, fn: Callable, priority: int = 0) -> None:
        if step not in self._handlers or step == "callback":
            raise ValueError(f"unknown step {step!r}; one of {STEPS[1:]}")
        self._seq += 1
        self._handlers[step].append((-priority, self._seq, fn))
        self._handlers[step].sort(key=lambda t: t[:2])

    def register_callback(self, kind: str, fn: Callable) -> None:
        self._callbacks[kind] = fn

    def register_verb(self, verb: str, fn: Callable) -> None:
        self._verbs[verb] = fn

    # -- who is heard --------------------------------------------------------------------------

    def handle(self, update: Update, late_tap: bool = False) -> None:
        link = self.links.of(update.user_id)
        if link is None:
            self._stranger(update)
            return
        self.links.set_blocked(link.device, False)
        ctx = Ctx(update, link, self.chat)
        if not self._in_rate(link.device):
            self._too_fast(ctx)
        elif update.kind == "callback":
            self._callback(ctx, late_tap)
        else:
            self._message(ctx)

    def _stranger(self, update: Update) -> None:
        """Nothing is shown to someone who is not linked: no answer, no log line. The one way in
        is a code that works, while one is waiting."""
        code = _code_in(update.text) if update.kind == "message" else ""
        usable = code and not update.forwarded and update.age(self.now()) <= LATE_S
        link = None
        if usable and self.links.waiting():
            link = self.links.redeem(code, update.user_id, update.name)
        if link is None:
            self.ignored()
            return
        self.chat.reply(link, self.welcome(Ctx(update, link, self.chat)))

    def _relink(self, ctx: Ctx) -> Reply | str | None:
        """A linked chat sends a new code, as from the page to get a link that may answer."""
        code = "" if ctx.late else _code_in(ctx.update.text)
        if not code or not self.links.waiting():
            return None
        link = self.links.redeem(code, ctx.update.user_id, ctx.update.name)
        if link is None:
            return None
        self.memory.forget(ctx.link.device)
        ctx.link = link
        return self.welcome(ctx)

    def _in_rate(self, chat: str) -> bool:
        now = self.now()
        seen = [t for t in self.memory.get(chat, "rate") or [] if now - t < 60]
        if len(seen) >= RATE_MAX:
            return False
        self.memory.set(chat, "rate", [*seen, now], 60)
        return True

    def _too_fast(self, ctx: Ctx) -> None:
        ctx.toast(TOO_FAST)
        if ctx.update.kind == "message" and not self.memory.get(ctx.link.device, "too_fast"):
            self.memory.set(ctx.link.device, "too_fast", True, 60)
            self.chat.reply(ctx.link, TOO_FAST)

    # -- messages ------------------------------------------------------------------------------

    def _message(self, ctx: Ctx) -> None:
        update = ctx.update
        age = update.age(self.now())
        if age > SILENT_S:
            return
        if update.forwarded:
            self.chat.reply(ctx.link, FORWARDED)
            return
        ctx.late = age > LATE_S
        command = update.text.startswith("/") and not update.text.startswith("//")
        if ctx.late and command:
            self.chat.reply(ctx.link, late_note(update))
            return
        out = self.route(ctx)
        if out:
            self.chat.reply(ctx.link, out)

    def route(self, ctx: Ctx) -> Reply | str | None:
        """What the first step that claims the message answers."""
        for step in STEPS[1:]:
            if ctx.late and step == "pending":
                continue
            for _, _, fn in list(self._handlers[step]):
                try:
                    out = fn(ctx)
                except OrberadError as error:
                    return say.code(say.refusal(self.voice, error), say.REFUSAL_MAX)
                except Exception as error:
                    self._report(step, error)
                    return FAILED
                if out is not None:
                    return out
        return NOTHING_SENT

    def _report(self, where: str, error: Exception) -> None:
        """Where it failed, never what the message of the exception holds."""
        trace = "".join(traceback.format_tb(error.__traceback__))
        self.log.error("%s handler failed: %s\n%s", where, type(error).__name__, trace)

    # -- taps ----------------------------------------------------------------------------------

    def _callback(self, ctx: Ctx, late: bool) -> None:
        update = ctx.update
        if self.memory.seen_callback(update.callback_id):
            ctx.toast()
            return
        parts = update.data.split("|", 2)
        try:
            if late:
                ctx.toast(LATE_TAP)
                self.dead(ctx)
            elif len(parts) != 3 or parts[0] != "v1":
                ctx.toast("Unknown button.")
            elif parts[1] == "t":
                self._verb(ctx, parts[2])
            elif fn := self._callbacks.get(parts[1]):
                fn(ctx, parts[2])
        except OrberadError as error:
            ctx.toast(say.cut(say.one_line(say.refusal(self.voice, error)), 200))
        except Exception as error:
            self._report("callback", error)
            ctx.toast(FAILED)
        ctx.toast()

    def _verb(self, ctx: Ctx, token: str) -> None:
        record = self.memory.token(token, ctx.link.device, ctx.update.message_id)
        fn = self._verbs.get(record["verb"]) if record else None
        if fn is None or record["used"]:
            ctx.toast(DEAD_TAP)
            self.dead(ctx)
        else:
            fn(ctx, record, token)
