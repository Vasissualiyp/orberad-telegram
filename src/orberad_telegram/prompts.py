"""Showing what an agent asks, and passing on the answer of a tap.

A permission prompt has buttons only on a message that shows all of it. A tap says what that
message showed (the digest of the prompt) and when the agent began to wait; core refuses an answer
to anything else. Buttons live an hour, work once, only in their chat on their message, and are
gone after a restart. Text that is typed never answers a permission prompt.
"""

from __future__ import annotations

import time

from orberad.kernel.errors import OrberadError, Refused

from orberad_telegram import say
from orberad_telegram.app import App
from orberad_telegram.asking import answers_review, question_view, view

WRITE_TTL = 600
FLOW_TTL = 3600
BODY_TTL = 2 * 86400
TYPED = "Typed text never answers a permission prompt"
CHANGED = "The prompt changed. Not answered."
UNCERTAIN = "It is not certain that the answer arrived. Look at the screen."
NOT_WAITING = "It is not waiting for an answer any more."
# refusals that say for sure that nothing reached the agent
NOT_DELIVERED = frozenset(
    (
        *("stale", "human_only", "unsupported", "busy", "dead", "bad_request"),
        *("inside_agent", "not_found", "viewer"),
    )
)
PROMPT_KINDS = ("permission", "question")


def send(
    app: App, link, prompt, more_rows: list | None = None, *, typed: bool = False
) -> int | None:
    reply, flow = view(app, link, prompt)
    if typed and prompt.kind != "question":
        way = "tap a button" if reply.rows else "answer it on the page"
        app.chat.reply(link, f"{TYPED}: {way}.")
    mid = app.chat.send(link, reply.html, [*(reply.rows or []), *(more_rows or [])])
    if mid is None:
        return None
    kind = "permission" if prompt.kind == "permission" else "question"
    app.told.add(
        link.device,
        mid,
        ref=prompt.ref,
        since=prompt.since,
        kind=kind,
        at=app.now(),
    )
    keep_body(app, link, mid, reply.html)
    if flow:
        app.memory.set(link.device, f"flow:{mid}", flow, FLOW_TTL)
    return mid


def show(app: App, link, ref: str, *, typed: bool = False) -> int | None:
    """Send what the agent asks now, `typed` after words that cannot answer it; None when it asks
    nothing."""
    prompt = app.channel().prompt(ref)
    return send(app, link, prompt, typed=typed) if prompt else None


def keep_body(app: App, link, mid: int, html: str) -> None:
    """What the message reads, for its last edit; after a restart only its buttons go."""
    app.memory.set(link.device, f"body:{mid}", html, BODY_TTL)


def finish(app: App, link, mid: int, note: str, text: str = "") -> None:
    """The last word of a prompt message, under its text: `note` is HTML, and no button stays."""
    text = text or app.memory.get(link.device, f"body:{mid}") or ""
    for name in ("body", "flow"):
        app.memory.pop(link.device, f"{name}:{mid}")
    if not text or not app.chat.edit(link, mid, f"{text}\n<b>{note}</b>"):
        app.chat.buttons(link, mid)


def _claim(app: App, link, mid: int, ref: str, since: str) -> list[int]:
    """This message and the open copies of its prompt in this chat. They are closed before the
    answer goes out: the agent moves on at once, and the notifier must not write on them then."""
    mids = [mid]
    for entry in app.told.entries(link.device):
        same = (entry["ref"], entry.get("since")) == (ref, since)
        if same and entry.get("kind") in PROMPT_KINDS and entry["mid"] != mid:
            mids.append(entry["mid"])
    return [n for n in mids if app.told.close(link.device, n) or n == mid]


def deliver(app: App, ctx, text: str, ref: str, summary: str, **answer) -> None:
    """Hand the answer to core and write what became of it on the message `text`."""
    link, mid = ctx.link, ctx.update.message_id
    mids = _claim(app, link, mid, ref, answer["expect_since"])

    def over(note: str) -> None:
        for each in mids:
            finish(app, link, each, note, text if each == mid else "")

    try:
        app.channel().answer(link.device, link.subject, ref, **answer)
    except Refused as error:
        if error.code == "stale":
            ctx.toast(CHANGED, True)
            over(CHANGED)
            if new := getattr(error, "prompt", None):
                send(app, link, new)
            return
        sure = error.code in NOT_DELIVERED or "relay" in error.extra
        note = say.refusal(app.voice, error) if sure else UNCERTAIN
        ctx.toast(say.cut(note, 200), True)
        over(say.code(note, say.REFUSAL_MAX))
        return
    except OrberadError:
        ctx.toast(UNCERTAIN, True)
        over(UNCERTAIN)
        return
    except Exception:
        ctx.toast(UNCERTAIN, True)
        over(UNCERTAIN)
        raise
    note = (
        f"Answered: {say.code(summary, 200)}, {time.strftime('%H:%M', time.localtime(app.now()))}"
    )
    ctx.toast("Answered.")
    over(note)


def _on_answer(app: App, ctx, record: dict, token: str) -> None:
    if not app.memory.use(token):
        ctx.toast()
        return
    deliver(
        app,
        ctx,
        record["body"],
        record["ref"],
        f"{record['n']} {say.cut(say.one_line(record['label']), 80)}",
        shown=record["digest"],
        expect_since=record["since"],
        choice=str(record["n"]),
        label=record["label"],
    )


# -- the steps of a question -----------------------------------------------------------------------


def _send_parts(app: App, ctx, flow: dict) -> None:
    prompt = flow["prompt"]
    parts = [flow["answers"][p.key] for p in prompt.parts if p.key in flow["answers"]]
    given = [v for a in parts for v in (*a["values"], a["text"]) if v]
    body = "\n".join(answers_review(app, flow))
    deliver(
        app,
        ctx,
        body,
        prompt.ref,
        say.cut(say.one_line(", ".join(given)), 120),
        shown=prompt.digest,
        expect_since=prompt.since,
        parts=parts,
    )


def _store(app: App, ctx, flow: dict) -> None:
    """Keep the flow and redraw its message."""
    mid = ctx.update.message_id
    app.memory.set(ctx.link.device, f"flow:{mid}", flow, FLOW_TTL)
    reply = question_view(app, flow)
    app.chat.edit(ctx.link, mid, reply.html, reply.rows)


def _keep(app: App, ctx, flow: dict, values: list, text: str) -> None:
    """One part is answered: go on, or send when there is nothing more."""
    prompt = flow["prompt"]
    key = prompt.parts[flow["index"]].key
    flow["answers"][key] = {"key": key, "values": values, "text": text}
    flow.update(index=flow["index"] + 1, chosen=set(), draft=None, writing=False)
    if len(prompt.parts) == 1:
        _send_parts(app, ctx, flow)
        return
    ctx.toast()
    _store(app, ctx, flow)


def _labels(part, numbers) -> list:
    return [o.label for o in part.options if o.n in numbers]


def _step(app: App, ctx, flow: dict, verb: str, record: dict) -> None:
    if verb == "q_send":
        _send_parts(app, ctx, flow)
        return
    if verb == "q_back":
        if flow["index"] >= len(flow["prompt"].parts):
            flow.update(index=0, answers={})
        flow.update(draft=None, writing=False)
        app.memory.pop(ctx.link.device, "write")
    else:
        part = flow["prompt"].parts[flow["index"]]
        if verb == "q_pick":
            _keep(app, ctx, flow, _labels(part, {record["n"]}), "")
            return
        if verb == "q_next":
            if not flow["chosen"] and part.required:
                ctx.toast("Choose at least one.", True)
                _store(app, ctx, flow)
                return
            _keep(app, ctx, flow, _labels(part, flow["chosen"]), "")
            return
        if verb == "q_keep":
            values = _labels(part, flow["chosen"]) if part.multi else []
            _keep(app, ctx, flow, values, flow["draft"])
            return
        if verb == "q_toggle":
            flow["chosen"] = flow["chosen"] ^ {record["n"]}
        elif verb == "q_write":
            flow["writing"] = True
            app.memory.set(ctx.link.device, "write", ctx.update.message_id, WRITE_TTL)
    ctx.toast()
    _store(app, ctx, flow)


def _on_question(app: App, ctx, record: dict, token: str) -> None:
    flow = app.memory.get(ctx.link.device, f"flow:{ctx.update.message_id}")
    fresh = flow and flow["key"] == record["key"] and flow["index"] == record["index"]
    if not fresh or not app.memory.use(token):
        dead(app, ctx)
        return
    _step(app, ctx, flow, record["verb"], record)


def _write_step(app: App, ctx) -> str | None:
    """The next plain message after "Write an answer" is the text of that part."""
    text = ctx.update.text.strip()
    mid = app.memory.get(ctx.link.device, "write")
    if not mid or not text or text.startswith("/") or ctx.update.image_file_ids:
        return None
    if ctx.update.reply_to and ctx.update.reply_to != mid:
        return None  # a reply to another message is meant for that one
    app.memory.pop(ctx.link.device, "write")
    flow = app.memory.get(ctx.link.device, f"flow:{mid}")
    if not flow or not flow["writing"]:
        return NOT_WAITING
    flow.update(draft=say.cut(say.clean(text), 2000), writing=False)
    reply = question_view(app, flow)
    app.chat.edit(ctx.link, mid, reply.html, reply.rows)
    return ""


def dead(app: App, ctx) -> None:
    """A button that does nothing any more: take the buttons away, and when the agent still
    waits, ask again in a new message."""
    mid = ctx.update.message_id
    entry = app.told.by_mid(ctx.link.device, mid)
    app.memory.pop(ctx.link.device, f"flow:{mid}")
    app.chat.buttons(ctx.link, mid)
    if entry and entry.get("kind") in PROMPT_KINDS and not entry.get("closed"):
        app.told.close(ctx.link.device, mid)
        show(app, ctx.link, entry["ref"])


def _on_prompt(app: App, ctx, record: dict, token: str) -> None:
    mid = show(app, ctx.link, record["ref"])
    ctx.toast("" if mid else NOT_WAITING)


def register(app: App, inbound) -> None:
    inbound.register("pending", lambda ctx: _write_step(app, ctx), priority=10)
    inbound.register_verb("answer", lambda c, r, t: _on_answer(app, c, r, t))
    inbound.register_verb("prompt", lambda c, r, t: _on_prompt(app, c, r, t))
    for verb in ("q_pick", "q_toggle", "q_next", "q_write", "q_keep", "q_back", "q_send"):
        inbound.register_verb(verb, lambda c, r, t: _on_question(app, c, r, t))
    inbound.dead = lambda ctx: dead(app, ctx)
