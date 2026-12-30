"""Writing to an agent: attach mode, replies, `@name`, photos and held messages.

While a chat is attached (thirty minutes, sliding) plain messages go to that agent. ``/cmd`` stays
a command of the bot and ``//cmd`` sends ``/cmd`` to the agent. A reply to a message about another
agent, or ``@name``, goes there instead. Text never answers a permission prompt: it is shown again
and needs a tap. A message older than ten minutes waits for [Send now].
"""

from __future__ import annotations

import re
import secrets
import time

from orberad.kernel.errors import OrberadError, Refused

from orberad_telegram import asking, prompts, say
from orberad_telegram.app import App, Req
from orberad_telegram.botapi import FILE_MAX, BotError
from orberad_telegram.chat import Reply, Tap
from orberad_telegram.reading import current, not_found, pick, replied, send_about, with_card

ATTACH_TTL = 30 * 60
HELD_TTL = 3600
RATE_MAX, RATE_WINDOW = 20, 60
ADDRESS_RE = re.compile(r"@([^\s@]{1,64})(?:\s+(.*))?", re.S)
IMAGE_TEXT = "See the attached image."
_SIGNS = ((b"\xff\xd8\xff", "jpg"), (b"\x89PNG\r\n\x1a\n", "png"))
UNCERTAIN = "It is not certain that the message arrived. Look at the screen."


def _banner(card) -> str:
    return "\n".join(
        (
            f"<b>Attached</b> to {say.name(card)} on {say.code(card.host, 40)}",
            "▸ plain messages go to the agent",
            "▸ whenever it stops you are told here, whatever /notify and /mute say",
            "▸ /detach stops it",
            "▸ <code>//cmd</code> sends a slash command to the agent",
        )
    )


def enter(app: App, link, card) -> None:
    app.memory.set(link.device, "attach", card.ref, ATTACH_TTL)
    # what it does now is known: only what comes next is told
    push = {"ref": card.ref, "since": card.state_since, "mid": None, "edits": 0, "edited": 0.0}
    app.memory.set(link.device, "push", push, ATTACH_TTL * 48)
    send_about(app, link, card, Reply(_banner(card)))


def detach_device(app: App, device: str) -> None:
    app.memory.pop(device, "attach")
    app.memory.pop(device, "push")


def attach(req: Req) -> Reply | str | None:
    app = req.app
    if not req.arg:
        ref = current(app, req.link.device)
        card = app.fleet.card(ref) if ref else None
        if card is None:
            return "Not attached. /attach NAME writes to one agent until /detach."
        return f"Attached to {say.name(card)} on {say.code(card.host, 40)}. /detach stops it."
    card, reply = pick(req, "attach", req.arg.split()[0])
    if reply:
        return reply
    enter(app, req.link, card)
    return None


def detach(req: Req) -> str:
    app = req.app
    ref = current(app, req.link.device)
    if not ref:
        return "Not attached."
    detach_device(app, req.link.device)
    card = app.fleet.card(ref)
    return f"Detached from {say.name(card)}." if card else "Detached."


# -- delivery --------------------------------------------------------------------------------------


def _rate_ok(app: App, device: str) -> bool:
    now = app.now()
    sent = [t for t in app.memory.get(device, "sends") or [] if now - t < RATE_WINDOW]
    if len(sent) >= RATE_MAX:
        return False
    app.memory.set(device, "sends", [*sent, now], RATE_WINDOW)
    return True


def _image(app: App, file_id: str) -> tuple[str, bytes] | str:
    """(file name, bytes), or why the photo cannot be passed on."""
    try:
        data = app.bot.get_file(file_id, FILE_MAX)
    except BotError as error:
        return "The photo is too large." if "too large" in error.description else "No photo came."
    for sign, suffix in _SIGNS:
        if data.startswith(sign):
            return f"photo.{suffix}", data
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "photo.webp", data
    return "That is no picture a chat can pass on."


def _refused(app: App, link, card, error: OrberadError) -> str:
    if isinstance(error, Refused) and error.code == "permission_pending":
        fresh = app.fleet.card(card.ref)
        if fresh and prompts.show(app, link, fresh.ref, typed=True) is not None:
            return ""
        return "Not sent: it waits for an answer. " + asking.ON_PAGE
    if getattr(error, "code", "") == "host_down" and "relay" not in error.extra:
        return UNCERTAIN
    return f"Not sent: {say.code(say.refusal(app.voice, error), say.REFUSAL_MAX)}"


def deliver(app: App, link, ref: str, text: str, image: str = "") -> tuple[bool, str]:
    """Send `text` (and the photo `image`) to the agent: (whether it was sent, what to say)."""
    attached = current(app, link.device) == ref
    card = app.fleet.card(ref)
    if card is None or card.state == "dead":
        if attached:
            detach_device(app, link.device)
        ended = "Ended, detached" if attached else "It has ended"
        return False, f"{ended}. Nothing was sent."
    if card.state == "needs_permission":
        if prompts.show(app, link, ref, typed=True) is None:
            return False, "Not sent: it waits for a permission answer. " + asking.ON_PAGE
        return False, ""  # typed text never answers: the prompt has the buttons
    if not _rate_ok(app, link.device):
        return False, "Too fast, not sent."
    attachments = None
    try:
        if image:
            found = _image(app, image)
            if isinstance(found, str):
                return False, found
            attachments = [app.fleet.upload(ref, *found)]
            text = text or IMAGE_TEXT
        app.fleet.send(ref, text, attachments)
    except OrberadError as error:
        return False, _refused(app, link, card, error)
    if attached:
        app.memory.touch(link.device, "attach", ATTACH_TTL)
    app.told.close_ref(link.device, ref)
    send_about(app, link, card, Reply(f"Sent to {say.name(card)}."))
    return True, ""


def _hold_data(app: App, link, ref: str, text: str, image: str) -> str:
    """Keep a message until a button decides about it; returns its id."""
    held = secrets.token_hex(8)
    app.memory.set(link.device, f"held:{held}", (ref, text, image), HELD_TTL)
    return held


def hold(req: Req, card, text: str, image: str) -> Reply:
    held = _hold_data(req.app, req.link, card.ref, text, image)
    when = time.strftime("%H:%M", time.localtime(req.ctx.update.date))
    buttons = [Tap("Send now", "send_held", {"held": held}, HELD_TTL)]
    buttons.append(Tap("Drop", "drop_held", {"held": held}, HELD_TTL))
    text = f"<b>Held</b>: your message from {when} was not sent to {say.name(card)}."
    return Reply(f"{text}\n<i>Send it now, or drop it.</i>", [buttons])


def _say(app: App, link, out: Reply | str) -> None:
    if out:
        app.chat.reply(link, out)


def _to(app: App, ctx, card, text: str) -> str:
    """One message of the chat for one agent, held when it is old."""
    image = ctx.update.image_file_ids[0] if ctx.update.image_file_ids else ""
    if ctx.late:
        out = hold(Req(app, ctx), card, text, image)
        _say(app, ctx.link, out)
        return ""
    return deliver(app, ctx.link, card.ref, text, image)[1]


# -- inbound steps ---------------------------------------------------------------------------------


def _body(update) -> str:
    text = update.text.strip()
    return "/" + text[2:].lstrip("/") if text.startswith("//") else text


def _sendable(update) -> bool:
    """A message that may be meant for an agent: text that is no command of the bot, or a photo."""
    if update.kind != "message" or update.other_media:
        return False
    text = update.text.strip()
    if text.startswith("/") and not text.startswith("//"):
        return False
    return bool(text or update.image_file_ids)


def _addressed(app: App, update) -> tuple[str, list, str]:
    """(name, agents, text) of "@name text", or of a photo with "@name"; the name is "" when the
    message addresses nobody."""
    found = ADDRESS_RE.fullmatch(update.text.strip())
    if not found or not (found[2] or update.image_file_ids):
        return "", [], ""
    return found[1], app.fleet.find(found[1]), found[2] or ""


def _attach_step(app: App, ctx) -> str | None:
    ref = current(app, ctx.link.device)
    if not ref or not _sendable(ctx.update):
        return None
    if replied(app, ctx) not in ("", ref) or _addressed(app, ctx.update)[1]:
        return None  # it names another agent
    card = app.fleet.card(ref)
    if card is None:
        detach_device(app, ctx.link.device)
        return "Ended, detached. Nothing was sent."
    return _to(app, ctx, card, _body(ctx.update))


def _reply_step(app: App, ctx) -> str | None:
    ref = replied(app, ctx)
    if not ref or not _sendable(ctx.update) or ctx.update.text.strip().startswith("@"):
        return None
    card = app.fleet.card(ref)
    return (
        "That agent is gone. Nothing was sent."
        if card is None
        else _to(app, ctx, card, _body(ctx.update))
    )


def _address_step(app: App, ctx) -> Reply | str | None:
    if not _sendable(ctx.update):
        return None
    name, cards, text = _addressed(app, ctx.update)
    if not name:
        return None
    if not cards:
        return f"Nothing was sent. {not_found(app, name)}"
    if len(cards) == 1:
        return _to(app, ctx, cards[0], text)
    image = ctx.update.image_file_ids[0] if ctx.update.image_file_ids else ""
    rows = []
    for card in cards[:8]:
        held = _hold_data(app, ctx.link, card.ref, text, image)
        rows.append([Tap(f"{card.name or card.sid} on {card.host}", "send_held", {"held": held})])
    return Reply("Several agents have that name. Which one?", rows)


# -- buttons ---------------------------------------------------------------------------------------


def _on_held(app: App, ctx, record: dict, token: str) -> None:
    mid = ctx.update.message_id
    held = app.memory.pop(ctx.link.device, f"held:{record['held']}")  # one decision
    app.chat.buttons(ctx.link, mid)
    if held is None:
        ctx.toast("Already handled.")
        return
    if record["verb"] == "drop_held":
        ctx.toast("Dropped.")
        app.chat.edit(ctx.link, mid, "<b>Dropped.</b>")
        return
    ctx.toast()
    sent, words = deliver(app, ctx.link, *held)
    app.chat.edit(ctx.link, mid, "<b>Sent.</b>" if sent else words or "<b>Not sent.</b>")


def _on_attach(app: App, ctx, record: dict, token: str) -> None:
    def show(req, card):
        enter(req.app, req.link, card)

    with_card(Req(app, ctx), record["ref"], show)


def register(app: App, inbound) -> None:
    inbound.register("attach", lambda ctx: _attach_step(app, ctx))
    inbound.register("reply", lambda ctx: _reply_step(app, ctx))
    inbound.register("address", lambda ctx: _address_step(app, ctx))
    for verb in ("send_held", "drop_held"):
        inbound.register_verb(verb, lambda c, r, t: _on_held(app, c, r, t))
    inbound.register_verb("attach", lambda c, r, t: _on_attach(app, c, r, t))
