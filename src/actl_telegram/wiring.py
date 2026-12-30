"""The features, plugged into the inbound steps."""

from __future__ import annotations

from actl_telegram import attach, help, menu, newagent, prefs, prompts, reading, shot
from actl_telegram.inbound import Inbound

WELCOME = "This chat is linked. /help says what it can do, /menu has buttons."


def inbound(app) -> Inbound:
    made = Inbound(
        app.chat,
        app.links,
        app.memory,
        ignored=app.status.ignore,
        now=app.now,
        voice=app.voice,
        log=app.log,
    )
    made.welcome = lambda ctx: WELCOME
    for feature in (menu, help, reading, prefs, prompts, attach, shot, newagent):
        feature.register(app, made)
    return made
