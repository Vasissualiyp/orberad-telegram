"""Text from outside, made safe to show in a chat, and the pieces messages are made of.

Every message is sent as HTML, so all of it goes through here: secrets are redacted, characters that
are not seen are dropped (or, in a prompt, spelled out), the rest is escaped and only ever shown
inside `<code>` or `<pre>`, where no address, command or mention is a link. Lengths are UTF-16 code
units, as Telegram counts them, and text is cut before it is escaped.
"""

from __future__ import annotations

import html
import re

from agentctl_core.kernel import redact
from agentctl_core.kernel.text import strip_ansi

LABEL_MAX = 40
REFUSAL_MAX = 600
# printable to Python and yet nothing on a screen: fillers, the empty braille cell, selectors
_BLANK = re.compile(
    "[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\ufe00-\ufe0f\uffa0\U000e0100-\U000e01ef]"
)


def seen(char: str, *, show: bool = False) -> str:
    """The character, or what stands for one that is not seen: a space for a space of another
    kind, else nothing; with `show` its number, as <U+202E>."""
    if char in "\n\t" or (char.isprintable() and not _BLANK.fullmatch(char)):
        return char
    if show:
        return f"<U+{ord(char):04X}>"
    return " " if char.isspace() else ""


def clean(value: object, *, show: bool = False) -> str:
    """Redacted and free of characters that are not seen; `show` spells them out."""
    text = redact.text(strip_ansi("" if value is None else str(value)))
    return "".join(seen(c, show=show) for c in text)


def hides(value: object) -> bool:
    """Whether showing `value` would change it: a secret, a sequence or an unseen character."""
    text = "" if value is None else str(value)
    return clean(text, show=True) != text


def one_line(value: object) -> str:
    return " ".join(clean(value).split())


def units(text: str) -> int:
    return len(text.encode("utf-16-le", "replace")) // 2


def cut(text: str, limit: int, mark: str = "…") -> str:
    """At most `limit` UTF-16 units, the mark included."""
    if units(text) <= limit:
        return text
    head = text.encode("utf-16-le", "replace")[: max(0, limit - units(mark)) * 2]
    return head.decode("utf-16-le", "ignore") + mark


def esc(text: str) -> str:
    return html.escape(text, quote=False)


def code(value: object, limit: int = 80) -> str:
    """One line of a name or another word from outside."""
    return f"<code>{esc(cut(one_line(value), limit) or '?')}</code>"


def pre(value: object, limit: int = 3000, *, show: bool = False) -> str:
    """A block of text from outside; "" when there is none."""
    text = cut(clean(value, show=show).strip("\n"), limit)
    return f"<pre>{esc(text)}</pre>" if text.strip() else ""


NAMES_ONLY = "Only names and states are sent (names_only). Open the page."


class Voice:
    """The one door for text of an agent: with names_only nothing of it comes through."""

    def __init__(self, names_only: bool) -> None:
        self.names_only = names_only

    def agent_text(self, value: object, limit: int = 160) -> str:
        """One clean line, not yet escaped; "" with names_only."""
        return "" if self.names_only else cut(one_line(value), limit)

    def line(self, value: object, limit: int = 160) -> str:
        """The same inside <code>, or ""."""
        text = self.agent_text(value, limit)
        return f"<code>{esc(text)}</code>" if text else ""

    def block(self, value: object, limit: int = 3000, *, show: bool = False) -> str:
        return "" if self.names_only else pre(value, limit, show=show)


def refusal(voice: Voice, error) -> str:
    """Core's refusal as a person is shown it: its own sentence, which may name agents and files.
    With names_only only the one that says how to reach a machine."""
    if voice.names_only and "relay" not in error.extra:
        return "It was refused. Open the page."
    return cut(one_line(error), REFUSAL_MAX)


def name(card) -> str:
    """How an agent is called: its name, else its short id."""
    return code(card.name or card.sid, 40)


def label(value: object, limit: int = LABEL_MAX) -> str:
    """The text of a button."""
    return cut(one_line(value), limit) or "?"
