"""What a message about a prompt reads, and which buttons it may carry.

A permission prompt has buttons only on a message that shows all of it: not when it was cut, hides
something, or does not fit in one Telegram message. A question is shown part by part.
"""

from __future__ import annotations

import html as htmllib
import re

from orberad_telegram import render, say
from orberad_telegram.app import App
from orberad_telegram.chat import Reply, Tap

FITS = 4096
NOTE_ROOM = say.REFUSAL_MAX + 40  # what became of the answer is written under the prompt
OPTION_CUT = 200
ON_PAGE = "Answer it on the page."
NOT_WHOLE = f"It holds something hidden (a secret or an unseen character) or is too long. {ON_PAGE}"
NO_OPTIONS = f"Its choices are not read yet. {ON_PAGE}"
A_MENU = f"This menu is not answered from a chat. {ON_PAGE}"
TOO_LONG = f"It does not fit in one message. {ON_PAGE}"
WRITE_NOW = "<i>Send your next message as the answer.</i>"


def fits(text: str, room: int = 0) -> bool:
    plain = htmllib.unescape(re.sub(r"</?(?:b|i|code|pre)>", "", text))
    return say.units(plain) + room <= FITS


def head(prompt) -> str:
    host = prompt.ref.partition("/")[0]
    asks = "asks for permission" if prompt.kind == "permission" else "asks you"
    icon = render.GLYPHS["needs_permission" if prompt.kind == "permission" else "waiting_input"]
    return f"{icon} {say.code(prompt.name, 40)} on {say.code(host, 40)} {asks}"


def why_not(app: App, link, prompt) -> str:
    """ "" when this message may carry answer buttons."""
    if app.voice.names_only:
        return say.NAMES_ONLY
    if why := app.channel().may_answer(link.device):
        return f"Not answerable here: {say.one_line(why)}. {ON_PAGE}"
    if prompt.kind == "screen":
        return A_MENU
    if prompt.kind == "permission":
        shown = [prompt.text, prompt.input, *(o.label for o in prompt.options)]
        if not prompt.whole or any(say.hides(text) for text in shown):
            return NOT_WHOLE
        if not prompt.options:
            return NO_OPTIONS
    elif not prompt.parts:
        return ON_PAGE
    return ""


def _option_lines(options, limit: int) -> list[str]:
    lines = []
    for option in options:
        text = f"{option.n}. {say.clean(option.label, show=True)}"
        if option.description:
            text += f" - {say.clean(option.description, show=True)}"
        lines.append(f"<code>{say.esc(say.cut(' '.join(text.split()), limit))}</code>")
    return lines


def _permission_body(app: App, prompt, limit: int) -> list[str]:
    parts = [app.voice.block(prompt.text, limit, show=True)]
    if prompt.input:
        parts += ["Input:", app.voice.block(prompt.input, limit, show=True)]
    if prompt.options and not app.voice.names_only:
        parts += _option_lines(prompt.options, limit)
    return [p for p in parts if p]


def permission(app: App, link, prompt) -> Reply:
    reason = why_not(app, link, prompt)
    text = "\n".join([head(prompt), *_permission_body(app, prompt, FITS * 2)])
    if not fits(text, NOTE_ROOM):
        reason = reason or TOO_LONG
        text = "\n".join([head(prompt), *_permission_body(app, prompt, 1200)])
        if not fits(text + reason):
            text = head(prompt)
    if reason:
        return Reply(f"{text}\n<i>{say.esc(reason)}</i>")
    fields = {"ref": prompt.ref, "since": prompt.since, "digest": prompt.digest, "body": text}
    rows = [
        [Tap(f"{o.n} {o.label}", "answer", {**fields, "n": o.n, "label": o.label})]
        for o in prompt.options
    ]
    return Reply(text, rows)


# -- questions -------------------------------------------------------------------------------------


def _part_body(app: App, part, limit: int) -> list[str]:
    lines = []
    if title := app.voice.line(part.title, 80):
        lines.append(title)
    lines.append(app.voice.block(part.text, limit, show=True))
    if not app.voice.names_only:
        lines += _option_lines(part.options, min(limit, FITS))
    return [line for line in lines if line]


def question_text(app: App, prompt, index: int) -> tuple[str, bool]:
    """(the message about one part, whether all of that part is in it)."""
    part = prompt.parts[index]
    start = [head(prompt)]
    if len(prompt.parts) > 1:
        start.append(f"<b>Part {index + 1} of {len(prompt.parts)}</b>")
    text = "\n".join([*start, *_part_body(app, part, FITS * 2)])
    if fits(text, NOTE_ROOM):
        return text, True
    text = "\n".join([*start, *_part_body(app, part, OPTION_CUT)])
    return (text if fits(text + TOO_LONG) else head(prompt)), False


def _flow_tap(label: str, verb: str, flow: dict, **fields) -> Tap:
    return Tap(label, verb, {"key": flow["key"], "index": flow["index"], **fields})


def _part_rows(flow: dict) -> list:
    part = flow["prompt"].parts[flow["index"]]
    last = len(flow["prompt"].parts) == 1
    rows = []
    if part.kind == "choice":
        for o in part.options:
            mark = ("☑ " if o.n in flow["chosen"] else "☐ ") if part.multi else ""
            verb = "q_toggle" if part.multi else "q_pick"
            rows.append([_flow_tap(f"{mark}{o.n} {o.label}", verb, flow, n=o.n)])
    if part.multi and part.kind == "choice":
        rows.append([_flow_tap("Send" if last else "Next", "q_next", flow)])
    if part.custom or part.kind != "choice":
        rows.append([_flow_tap("Write an answer", "q_write", flow)])
    return rows


def answers_review(app: App, flow: dict) -> list[str]:
    lines = [head(flow["prompt"]), "<b>Your answers</b>"]
    for number, part in enumerate(flow["prompt"].parts, 1):
        answer = flow["answers"].get(part.key, {})
        given = ", ".join([*answer.get("values", ()), answer.get("text", "")]).strip(", ")
        lines.append(f"{number}. {say.code(given, 300)}")
    return lines


def question_view(app: App, flow: dict) -> Reply:
    """What the message of a question reads at this point of answering it."""
    prompt = flow["prompt"]
    if flow["index"] >= len(prompt.parts):
        rows = [
            [_flow_tap("Send answers", "q_send", flow), _flow_tap("Start over", "q_back", flow)]
        ]
        return Reply("\n".join(answers_review(app, flow)), rows)
    text, whole = question_text(app, prompt, flow["index"])
    if not whole:
        return Reply(f"{text}\n<i>{say.esc(TOO_LONG)}</i>")
    if flow["draft"] is not None:
        more = len(prompt.parts) > 1
        rows = [[_flow_tap("Send", "q_keep", flow), _flow_tap("Cancel", "q_back", flow)]]
        note = "Your answer" + (" to this part" if more else "")
        return Reply(f"{text}\n\n{note}:\n{say.pre(flow['draft'], 600)}", rows)
    if flow["writing"]:
        return Reply(f"{text}\n\n{WRITE_NOW}", [[_flow_tap("Cancel", "q_back", flow)]])
    return Reply(text, _part_rows(flow))


def new_flow(prompt) -> dict:
    return {
        "key": prompt.digest[:12],
        "prompt": prompt,
        "index": 0,
        "answers": {},
        "chosen": set(),
        "draft": None,
        "writing": False,
    }


def view(app: App, link, prompt) -> tuple[Reply, dict | None]:
    """(the message, the answering it starts)."""
    if prompt.kind == "permission":
        return permission(app, link, prompt), None
    reason = why_not(app, link, prompt)
    if not reason:
        flow = new_flow(prompt)
        return question_view(app, flow), flow
    text = head(prompt)
    if prompt.parts and not app.voice.names_only:
        text = question_text(app, prompt, 0)[0]
    elif prompt.text:
        block = app.voice.block(prompt.text, 1500, show=True)
        text = f"{text}\n{block}" if block else text
    return Reply(f"{text}\n<i>{say.esc(reason)}</i>"), None
