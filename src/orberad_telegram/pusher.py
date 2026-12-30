"""Tells the attached chat what its agent says and does.

For each attached agent: when it finishes or stops to ask, its answer or its prompt with the
buttons that fit; while it works, one "working" message with the last lines of its screen, edited
at most every twenty seconds and thirty times a turn, deleted at the end; when it is gone, say so
and detach. The ordinary notification of that agent is held back while attached.
"""

from __future__ import annotations

import re

from orberad_telegram import attach, notifier, prompts, render, say
from orberad_telegram.app import App
from orberad_telegram.chat import Reply
from orberad_telegram.reading import PUSHED, send_about, state_rows

FINAL = {"done", "waiting_input", "needs_permission", "limited", "error"}
EDIT_EVERY, MAX_EDITS = 20, 30
FINAL_CUT = 3000
PROGRESS_LINES, SCREEN_LINES = 3, 120
CHROME = re.compile(
    r"^[\s─━│┃╭╮╰╯┌┐└┘├┤┬┴┼═║▔▁▏▕\-–—_|]*$|^\s*(\?\s+for shortcuts|⏵⏵|✻|esc to interrupt)", re.I
)


def last_lines(text: str, n: int = PROGRESS_LINES) -> str:
    lines = [ln.rstrip() for ln in str(text).splitlines() if ln.strip() and not CHROME.match(ln)]
    return "\n".join(lines[-n:])


def _final_words(app: App, card) -> str:
    said = [t for t in app.fleet.turns(card.ref, 6) if t.role == "assistant" and t.text.strip()]
    return said[-1].text.strip() if said else ""


def final_message(app: App, card) -> Reply:
    if card.state in ("error", "limited"):
        return notifier.message(app, card, card.state)
    lines = [render.head(card, app.now())]
    if not app.voice.names_only and (words := _final_words(app, card)):
        if say.units(words) > FINAL_CUT:
            more = f"\n… {say.code('/turns ' + (card.name or card.sid))} for more"
            lines.append(app.voice.block(words, FINAL_CUT) + more)
        else:
            lines.append(app.voice.block(words, FINAL_CUT))
    return Reply("\n".join(lines), state_rows(card))


def _drop_progress(app: App, link, push: dict) -> None:
    if push["mid"]:
        app.chat.delete(link, push["mid"])
    push.update(mid=None, edits=0, edited=0.0, text="")


def _progress(app: App, link, card, push: dict) -> None:
    now = app.now()
    if push["mid"] and (now - push["edited"] < EDIT_EVERY or push["edits"] >= MAX_EDITS):
        return
    lines = ""
    if not app.voice.names_only:  # cleaned whole: a secret may begin above the lines shown
        lines = last_lines(say.clean(app.fleet.screen(card.ref, SCREEN_LINES, ansi=False).text))
    text = f"{render.GLYPHS['working']} <b>working</b> · {say.name(card)}"
    if block := app.voice.block(lines, 700):
        text += f"\n{block}"
    if push["mid"] is None:
        push["mid"] = send_about(app, link, card, Reply(text))
    elif text == push["text"]:
        return
    else:
        app.chat.edit(link, push["mid"], text)
        push["edits"] += 1
    push.update(text=text, edited=now)


def _one(app: App, link, ref: str) -> None:
    push = app.memory.get(link.device, "push")
    card = app.fleet.card(ref)
    if card is None or card.state == "dead":
        if push:
            _drop_progress(app, link, push)
        attach.detach_device(app, link.device)
        app.chat.reply(link, f"<b>Ended</b>, detached: {say.name(card) if card else 'the agent'}.")
        return
    if not push or push["ref"] != ref:
        return
    push.setdefault("text", "")
    new = card.state_since != push["since"]
    if card.state in FINAL:
        if new:
            push["since"] = card.state_since
            _drop_progress(app, link, push)
            asks = card.state in ("needs_permission", "waiting_input")
            if not asks or prompts.show(app, link, ref) is None:
                send_about(app, link, card, final_message(app, card), PUSHED)
    elif card.state == "working":
        if new:
            push["since"] = card.state_since
            _drop_progress(app, link, push)
        _progress(app, link, card, push)


def tick(app: App) -> None:
    """One look at every attached chat."""
    for link in app.links.all():
        ref = attach.current(app, link.device)
        if not ref or app.links.blocked(link.device):
            continue
        try:
            _one(app, link, ref)
        except Exception as error:  # one chat must not stop the others
            app.log.warning("telegram: the attached chat was not told: %s", type(error).__name__)
