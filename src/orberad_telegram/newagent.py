"""Starting an agent from the chat (/new) and continuing limited ones (/continue).

The place is picked from the folders core offers, never typed; kind from the kinds it knows. The
menu flow shows what will happen and waits for a tap before either of these does anything.
"""

from __future__ import annotations

from orberad.kernel.errors import OrberadError

from orberad_telegram import say
from orberad_telegram.app import App, Req
from orberad_telegram.chat import Reply, Tap
from orberad_telegram.reading import send_about, state_rows, with_card

PLACES_MAX = 12
NOTHING = "Nothing to continue: no limited agent's limit has ended."
SEP = "\x00"


def places(app: App, values: dict) -> list:
    """[(label, "host\\0path")] of the folders used lately and the projects."""
    options = app.fleet.start_options()
    found = [(r["host"], r["path"], "") for r in options.recent]
    found += [(p["host"], p["path"], p["name"]) for p in options.projects]
    out, seen = [], set()
    for host, path, name in found:
        if (host, path) in seen or len(out) >= PLACES_MAX:
            continue
        seen.add((host, path))
        title = name or path.rstrip("/").rsplit("/", 1)[-1] or path
        out.append(
            (say.cut(f"{say.one_line(title)} on {say.one_line(host)}", 40), f"{host}{SEP}{path}")
        )
    return out


def kinds(app: App, values: dict) -> list:
    host, _, _ = values.get("place", "").partition(SEP)
    options = app.fleet.start_options(host=host or None)
    ranked = sorted(options.kinds, key=lambda k: not k.default)
    return [(k.label, k.id) for k in ranked]


def _local(app: App, host: str) -> bool:
    return any(h.name == host and h.local for h in app.fleet.start_options().hosts)


def start(req: Req):
    app, values = req.app, req.values
    host, _, path = values["place"].partition(SEP)
    if req.dry:
        where = f"{say.code(values['kind'], 30)} in {say.code(path, 200)} on {say.code(host, 40)}"
        return f"Start {where} with:\n{say.pre(values['prompt'], 1500)}"
    card = app.fleet.start(
        kind=values["kind"],
        cwd=path,
        prompt=values["prompt"],
        host=None if _local(app, host) else host,
    )
    reply = Reply(f"Started {say.name(card)} on {say.code(card.host, 40)}.", state_rows(card))
    send_about(app, req.link, card, reply)
    return None


def _ended(app: App) -> list:
    now = app.now()
    return [
        c
        for c in app.fleet.cards()
        if c.state == "limited" and c.limit and c.limit.reset_at and c.limit.reset_at <= now
    ]


def _continue(app: App, cards) -> str:
    lines = []
    for card in cards:
        try:
            app.fleet.continue_(card)
        except OrberadError as error:
            why = say.code(say.refusal(app.voice, error), say.REFUSAL_MAX)
            lines.append(f"{say.name(card)}: {why}")
        else:
            lines.append(f"Continue sent to {say.name(card)}.")
    return "\n".join(lines)


def resume_limited(req: Req):
    cards = _ended(req.app)
    if req.dry:
        req.values["refs"] = [c.ref for c in cards]  # "Do it" is about these and no others
    cards = [c for c in cards if c.ref in req.values["refs"]]
    if not cards:
        return Reply(NOTHING)
    if req.dry:
        names = ", ".join(say.name(c) for c in cards[:20])
        return f'Send "continue" to {len(cards)}: {names}'
    return _continue(req.app, cards)


def _ask_one(req: Req, card):
    buttons = [Tap("✅ Do it", "resume_do", {"ref": card.ref}, 600)]
    send_about(req.app, req.link, card, Reply(f'Send "continue" to {say.name(card)}?', [buttons]))


def _on_one(app: App, ctx, record: dict, token: str) -> None:
    with_card(Req(app, ctx), record["ref"], _ask_one)


def _on_do(app: App, ctx, record: dict, token: str) -> None:
    if not app.memory.use(token):
        ctx.toast()
        return
    app.chat.buttons(ctx.link, ctx.update.message_id)
    with_card(Req(app, ctx), record["ref"], lambda req, card: Reply(_continue(app, [card])))


def register(app: App, inbound) -> None:
    inbound.register_verb("resume_one", lambda c, r, t: _on_one(app, c, r, t))
    inbound.register_verb("resume_do", lambda c, r, t: _on_do(app, c, r, t))
