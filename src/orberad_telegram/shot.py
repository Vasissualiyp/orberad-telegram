"""`/screen NAME`: what is on an agent's terminal, as a picture or as text.

Secrets are looked for in the coloured text and in the bare text: where colouring hides one from
the first, the bare redacted text is drawn.
"""

from __future__ import annotations

import threading

from orberad.kernel import redact
from orberad.kernel.text import strip_ansi

from orberad_telegram import picture, say
from orberad_telegram.app import App, Req
from orberad_telegram.chat import Reply
from orberad_telegram.reading import mark_seen, name_and_number, pick, with_card

DEFAULT_LINES = 60
PER_AGENT_SECONDS = 10
PER_HOUR = 30
TEXT_LINES, TEXT_CHARS = 25, 3500
_DRAWING = threading.Lock()  # one browser at a time


def check_rate(app: App, device: str, ref: str) -> str:
    """ "" when a screen may be read now, else why not."""
    now = app.monotonic()
    taken = [(t, r) for t, r in app.memory.get(device, "screens") or [] if now - t < 3600]
    if any(r == ref and now - t < PER_AGENT_SECONDS for t, r in taken):
        return f"One screen of an agent in {PER_AGENT_SECONDS} seconds."
    if len(taken) >= PER_HOUR:
        return f"At most {PER_HOUR} screens an hour."
    app.memory.set(device, "screens", [*taken, (now, ref)], 3600)
    return ""


def _visible(text: str) -> str:
    """Without characters that are not seen; the sequences that colour stay."""
    return "".join(c if c in "\x1b\x07" else say.seen(c) for c in text)


def redacted(text: str) -> str:
    """The coloured text with secrets taken out, or the bare one where colour hid a secret."""
    text = _visible(text)
    coloured = redact.text(text)
    bare = redact.text(strip_ansi(text))
    return coloured if strip_ansi(coloured) == bare else bare


def text_reply(card, text: str, note: str = "") -> Reply:
    lines = [line.rstrip() for line in strip_ansi(text).rstrip().split("\n")[-TEXT_LINES:]]
    tail = "\n".join(lines)
    while say.units(tail) > TEXT_CHARS:
        tail = tail.split("\n", 1)[1] if "\n" in tail else say.cut(tail, TEXT_CHARS)
    body = say.pre(tail, TEXT_CHARS) or "<i>(empty screen)</i>"
    head = f"Screen of {say.name(card)}" + (f" <i>({say.esc(note)})</i>" if note else "")
    return Reply(f"{head}\n{body}")


def _record(app: App, link, mid: int | None, card) -> None:
    """Seen only once the screen has arrived."""
    if mid is not None:
        app.told.add(link.device, mid, ref=card.ref, since=card.state_since, kind="about")
        mark_seen(app, link, card)


def _draw(app: App, link, card, text: str) -> None:
    try:
        with _DRAWING:
            title = f"{card.name or card.sid} on {card.host}"
            png = picture.render(app.settings.browser, text, title)
    except picture.RenderUnavailable as error:
        app.log.warning("telegram: no picture of a screen: %s", error)
        reply = text_reply(card, text, "no picture")
        _record(app, link, app.chat.reply(link, reply), card)
        return
    mid = app.chat.send(link, f"Screen of {say.name(card)}", photo=png)
    if mid is None:
        mid = app.chat.reply(link, text_reply(card, text, "the picture did not arrive"))
    _record(app, link, mid, card)


def show(app: App, link, card, lines: int = DEFAULT_LINES) -> str:
    """Send the screen; returns what to say instead, "" when it is on its way."""
    if app.voice.names_only:
        return say.NAMES_ONLY
    if why := check_rate(app, link.device, card.ref):
        return why
    lines = min(max(lines, 1), picture.LINES_MAX)
    found = app.fleet.screen(card.ref, picture.LINES_MAX)  # a secret may begin above the part shown
    text = "\n".join(redacted(found.text).split("\n")[-lines:])
    if not app.settings.browser:
        _record(app, link, app.chat.reply(link, text_reply(card, text)), card)
    else:
        app.spawn(_draw, app, link, card, text)
    return ""


def screen(req: Req) -> Reply | str | None:
    if req.app.voice.names_only:
        return say.NAMES_ONLY
    name, lines = name_and_number(req, DEFAULT_LINES)
    card, reply = pick(req, "screen", name, lines=lines)
    return reply or show(req.app, req.link, card, lines) or None


def start_thread(target, *args) -> threading.Thread:
    thread = threading.Thread(target=target, args=args, name="telegram-picture", daemon=True)
    thread.start()
    return thread


def register(app: App, inbound) -> None:
    def on_screen(ctx, record, token):
        def run(req, card):
            why = show(app, req.link, card, record.get("lines", DEFAULT_LINES))
            return Reply(why) if why else None

        with_card(Req(app, ctx), record["ref"], run)

    inbound.register_verb("screen", on_screen)
