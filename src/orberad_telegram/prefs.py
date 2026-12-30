"""What this chat is told and when, and ending the link."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from orberad_telegram import links as linksmod
from orberad_telegram import render
from orberad_telegram.app import Req
from orberad_telegram.chat import Reply, Tap

KIND_LABELS = {
    "permission": "Permission prompts",
    "question": "Questions",
    "error": "Errors",
    "done": "Finished",
    "limited": "At a limit",
}
MUTE_MAX_S = 7 * 86400
_SPAN = re.compile(r"(\d{1,4})([mh])")
_QUIET = re.compile(r"(\d\d:\d\d)\s*-\s*(\d\d:\d\d)")


def span_of(text: str) -> int | None:
    """Seconds of "30m" or "2h", at most a week."""
    found = _SPAN.fullmatch(text.strip().lower())
    if not found or not int(found[1]):
        return None
    return min(int(found[1]) * (60 if found[2] == "m" else 3600), MUTE_MAX_S)


def mute_for(app, device: str, seconds: int) -> None:
    until = None
    if seconds:
        until = datetime.fromtimestamp(app.now() + seconds, UTC).isoformat()
    app.links.set_prefs(device, muted_until=until)


def muted_until(prefs: dict, now: float) -> float:
    """When the mute ends, 0 while it is not muted."""
    until = prefs["muted_until"]
    at = datetime.fromisoformat(until).timestamp() if until else 0
    return at if at > now else 0


def describe(prefs: dict, now: float) -> str:
    on = [KIND_LABELS[k].lower() for k in linksmod.KINDS if prefs["kinds"][k]]
    lines = ["<b>Notifications</b>", "You are told of: " + (", ".join(on) or "nothing")]
    quiet = prefs["quiet"]
    lines.append(f"Quiet hours: {quiet[0]} to {quiet[1]}" if quiet else "Quiet hours: none")
    if at := muted_until(prefs, now):
        lines.append(f"Muted until {render.when(at, now)}")
    return "\n".join(lines)


def panel(app, device: str) -> Reply:
    prefs = app.links.prefs(device)
    rows = []
    for kind in linksmod.KINDS:
        on = prefs["kinds"][kind]
        label = f"{'✅' if on else '▫'} {KIND_LABELS[kind]}"
        rows.append([Tap(label, "kind", {"kind": kind, "value": not on})])
    mutes = [("Mute 30 min", 1800), ("Mute 2 h", 7200)]
    if muted_until(prefs, app.now()):
        mutes.append(("Unmute", 0))
    rows.append([Tap(label, "mute", {"seconds": s}) for label, s in mutes])
    return Reply(describe(prefs, app.now()), rows)


def notify(req: Req) -> Reply | str:
    words = req.arg.split(maxsplit=1)
    if not words:
        return panel(req.app, req.link.device)
    if words[0].lower() == "quiet" and len(words) == 2:
        value = words[1].strip().lower()
        if value == "off":
            req.app.links.set_prefs(req.link.device, quiet=None)
            return panel(req.app, req.link.device)
        found = _QUIET.fullmatch(value)
        # checked before it is stored: a mistake must not drop the hours that were set
        if found and linksmod.clean_prefs({"quiet": list(found.groups())})["quiet"]:
            req.app.links.set_prefs(req.link.device, quiet=list(found.groups()))
            return panel(req.app, req.link.device)
    return "Usage: /notify, /notify quiet 22:00-07:00, /notify quiet off"


def mute(req: Req) -> Reply | str:
    word = req.arg.strip().lower()
    if not word:
        return panel(req.app, req.link.device)
    seconds = 0 if word == "off" else span_of(word)
    if seconds is None:
        return "Usage: /mute 30m, /mute 2h or /mute off"
    mute_for(req.app, req.link.device, seconds)
    return panel(req.app, req.link.device)


def unpair(req: Req) -> str | None:
    if req.dry:
        return "Unlink this chat? It needs a new code to come back."
    app, link = req.app, req.link
    app.chat.reply(link, "This chat is unlinked.")  # nothing can be sent afterwards
    app.links.unlink(link)
    app.memory.forget(link.device)
    app.told.forget(link.device)
    return None


def register(app, inbound) -> None:
    def refresh(ctx) -> None:
        reply = panel(app, ctx.link.device)
        app.chat.edit(ctx.link, ctx.update.message_id, reply.html, reply.rows)

    def on_kind(ctx, record, token):
        app.links.set_prefs(ctx.link.device, kinds={record["kind"]: record["value"]})
        ctx.toast()
        refresh(ctx)

    def on_mute(ctx, record, token):
        mute_for(app, ctx.link.device, record["seconds"])
        ctx.toast("Muted." if record["seconds"] else "Not muted.")
        refresh(ctx)

    inbound.register_verb("kind", on_kind)
    inbound.register_verb("mute", on_mute)
