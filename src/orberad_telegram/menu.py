"""Typed commands and the panel of buttons (`/menu`).

Pages and actions come from `actions.toml`. Buttons carry ``v1|n|<page>`` (navigation, edited in
place), ``v1|a|<action>`` (start an action) or a token with verb ``menu`` (anything with state: a
choice, Do it / Edit / Cancel). Multi-step flows keep a ``pending`` section per chat for ten
minutes: the next plain message fills the next argument. An action with ``confirm`` shows a
[Do it] [Edit] [Cancel] step first; a confirmation is used once and lives ten minutes.
"""

from __future__ import annotations

import secrets

from orberad.kernel.errors import OrberadError

from orberad_telegram import registry, say
from orberad_telegram.app import App, Req
from orberad_telegram.chat import Reply, Tap
from orberad_telegram.help import page_help_view, unknown_hint

PENDING_TTL = 600
CHOICES_MAX = 12
CANCELLED = "✖ Cancelled."
STALE = "Expired or already handled, start again."
HOME_ROW = [("Menu", "v1|n|home")]


def _button(reg, ident: str) -> tuple:
    entry = reg.entry(ident)
    return (entry.label, f"v1|n|{ident}" if ident in reg.pages else f"v1|a|{ident}")


def page_view(page_id: str, reg=None) -> Reply:
    reg = reg or registry.get()
    page = reg.pages[page_id]
    rows = [[_button(reg, i) for i in row] for row in page.rows]
    foot = []
    if page_id != "home":
        foot.append(("⬅ Back", f"v1|n|{reg.parents().get(page_id) or 'home'}"))
    foot.append(("?", f"v1|n|?{page_id}"))
    head = f"<b>{say.esc(page.title)}</b> · <i>{say.esc(page.summary)}</i>"
    return Reply(head, [*rows, foot])


def _show(req: Req, mid: int, reply: Reply) -> int:
    """Edit `mid` in place, or send a new message when there is none or the edit fails."""
    if mid and req.app.chat.edit(req.link, mid, reply.html, reply.rows):
        return mid
    return req.app.chat.send(req.link, reply.html, reply.rows) or 0


def _strip(req: Req, mid: int) -> None:
    if mid:
        req.app.chat.buttons(req.link, mid)


# -- running ---------------------------------------------------------------------------------------


def run(req: Req, action) -> Reply | str | None:
    if action.kind == "page":
        return page_view(action.target)
    return registry.resolve_handler(action.target)(req)


def start_action(req: Req, action, mid: int = 0) -> None:
    """Run `action` now, or begin its flow of questions and confirmation."""
    if action.args or action.confirm:
        refusal = req.app.voice.names_only and action.id == "new"
        if refusal:  # places and kinds name folders
            _show(req, mid, Reply(say.NAMES_ONLY))
            return
        pend = {"action": action.id, "args": {}, "next": None, "stage": "args", "mid": mid}
        _advance(req, {**pend, "nonce": secrets.token_hex(4)}, mid)
        return
    reply = run(req, action)
    if reply:
        reply = Reply(reply) if isinstance(reply, str) else reply
        _show(req, mid if action.kind == "page" else 0, reply)


def _choices(req: Req, arg, values: dict) -> list:
    """[(label, value)] the person picks from; [] when anything may be typed."""
    if not arg.choices_from:
        return []
    return registry.resolve_handler(registry.CHOICE_SOURCES[arg.choices_from])(req.app, values)


def _token_row(pend: dict, buttons) -> list:
    return [
        Tap(label, "menu", {"op": op, "nonce": pend["nonce"], **extra}, PENDING_TTL)
        for label, op, extra in buttons
    ]


def _save(req: Req, pend: dict) -> None:
    req.app.memory.set(req.link.device, "pending", pend, PENDING_TTL)


def _ask(req: Req, action, arg, pend: dict, mid: int) -> None:
    choices = _choices(req, arg, pend["args"])[:CHOICES_MAX]
    if arg.choices_from and not choices:
        _show(req, mid, Reply("There is nothing to choose from.", [HOME_ROW]))
        req.app.memory.pop(req.link.device, "pending")
        return
    rows = [_token_row(pend, [(label, "choose", {"value": v})]) for label, v in choices]
    rows.append(_token_row(pend, [("✖ Cancel", "cancel", {})]))
    hint = "" if choices else "\n\n<i>Reply with text, or /cancel.</i>"
    text = f"<b>{say.esc(action.label)}</b>\n\n{say.esc(arg.prompt or arg.name + '?')}{hint}"
    pend["mid"] = _show(req, mid, Reply(text, rows))
    _save(req, pend)


def _confirm(req: Req, action, pend: dict, mid: int) -> None:
    preview = run(Req(req.app, req.ctx, values=pend["args"], dry=True), action)
    if isinstance(preview, Reply):  # nothing to confirm: it says why
        req.app.memory.pop(req.link.device, "pending")
        _show(req, mid, preview)
        return
    pend["stage"] = "confirm"
    text = f"<b>Confirm</b> · <i>{say.esc(action.label)}</i>\n\n{preview}"
    buttons = [("✅ Do it", "do", {}), ("✖ Cancel", "cancel", {})]
    if action.args:
        buttons.insert(1, ("✏ Edit", "edit", {}))
    pend["mid"] = _show(req, mid, Reply(text, [_token_row(pend, buttons)]))
    _save(req, pend)


def _advance(req: Req, pend: dict, mid: int) -> None:
    """Ask for the next missing argument, or confirm, or run."""
    action = registry.get().actions[pend["action"]]
    for arg in action.args:
        if arg.name in pend["args"]:
            continue
        if arg.default is not None:
            pend["args"][arg.name] = arg.default
            continue
        pend.update(next=arg.name, stage="args")
        _ask(req, action, arg, pend, mid)
        return
    pend["next"] = None
    if action.confirm:
        _confirm(req, action, pend, mid)
        return
    req.app.memory.pop(req.link.device, "pending")
    _finish(req, action, pend["args"], mid)


def _finish(req: Req, action, values: dict, mid: int) -> None:
    try:
        reply = run(Req(req.app, req.ctx, values=values), action)
    except OrberadError as error:  # core's refusal is a whole sentence: show it
        reply = say.code(say.refusal(req.app.voice, error), say.REFUSAL_MAX)
    if reply:
        _show(req, mid, Reply(reply, [HOME_ROW]) if isinstance(reply, str) else reply)
    else:
        _strip(req, mid)


# -- inbound ---------------------------------------------------------------------------------------


def _pending_step(app: App, ctx) -> str | None:
    """A plain message that answers the open question of a flow."""
    text = ctx.update.text.strip()
    req = Req(app, ctx)
    pend = app.memory.get(ctx.link.device, "pending")
    if text.lower().split("@")[0] == "/cancel":
        if not pend:
            return None
        app.memory.pop(ctx.link.device, "pending")
        _strip(req, pend["mid"])
        return CANCELLED
    if not pend or pend["stage"] != "args" or not pend["next"] or not text or text.startswith("/"):
        return None
    action = registry.get().actions[pend["action"]]
    arg = next(a for a in action.args if a.name == pend["next"])
    if ctx.update.image_file_ids:
        return None
    choices = _choices(req, arg, pend["args"])
    if choices:
        match = [v for label, v in choices if label.casefold() == text.casefold()]
        if not match:
            return "Choose one of the buttons, or /cancel."
        text = match[0]
    _strip(req, pend["mid"])
    pend["args"][arg.name] = text
    _advance(req, pend, 0)
    return ""


def _slash_step(app: App, ctx) -> Reply | str | None:
    text = ctx.update.text
    if not text.startswith("/") or text.startswith("//") or ctx.update.image_file_ids:
        return None
    word, _, arg = text[1:].partition(" ")
    name, _, bot = word.partition("@")
    if bot and bot.casefold() != app.username.casefold():
        return ""  # a command for another bot
    reg = registry.get()
    action = reg.command(name.lower())
    if action is None:
        return say.esc(unknown_hint(name, reg))
    req = Req(app, ctx, arg=arg.strip())
    if action.args or action.confirm:
        start_action(req, action)
        return ""
    return run(req, action) or ""  # "": it sent what it had to say itself


def _on_nav(app: App, ctx, payload: str) -> None:
    reg = registry.get()
    helping, page_id = payload.startswith("?"), payload.removeprefix("?")
    if page_id not in reg.pages:
        ctx.toast("This button has expired.", True)
        return
    ctx.toast()
    app.memory.pop(ctx.link.device, "pending")
    reply = page_help_view(page_id, reg) if helping else page_view(page_id, reg)
    _show(Req(app, ctx), ctx.update.message_id, reply)


def _on_action(app: App, ctx, payload: str) -> None:
    action = registry.get().actions.get(payload)
    if action is None:
        ctx.toast("This button has expired.", True)
        return
    ctx.toast()
    start_action(Req(app, ctx), action, ctx.update.message_id if action.kind == "page" else 0)


def _on_token(app: App, ctx, record: dict, token: str) -> None:
    req, mid = Req(app, ctx), ctx.update.message_id
    device = ctx.link.device
    pend = app.memory.get(device, "pending")
    if not pend or pend["nonce"] != record["nonce"]:
        ctx.toast(STALE, True)
        _strip(req, mid)
        return
    ctx.toast()
    op = record["op"]
    if op == "cancel":
        app.memory.pop(device, "pending")
        _show(req, mid, Reply(CANCELLED, [HOME_ROW]))
    elif op == "choose" and pend["next"]:
        pend["args"][pend["next"]] = record["value"]
        _advance(req, pend, mid)
    elif op == "edit":
        _advance(req, {**pend, "args": {}, "nonce": secrets.token_hex(4)}, mid)
    elif op == "do" and pend["stage"] == "confirm" and app.memory.use(token):
        pend = app.memory.pop(device, "pending")
        if pend:
            _finish(req, registry.get().actions[pend["action"]], pend["args"], mid)


def publish_commands(bot, reg=None) -> None:
    """`setMyCommands` from the registry's ``menu = true`` actions."""
    bot.set_commands((reg or registry.get()).menu_commands())


def register(app: App, inbound) -> None:
    inbound.register("pending", lambda ctx: _pending_step(app, ctx))
    inbound.register("slash", lambda ctx: _slash_step(app, ctx))
    inbound.register_callback("n", lambda ctx, payload: _on_nav(app, ctx, payload))
    inbound.register_callback("a", lambda ctx, payload: _on_action(app, ctx, payload))
    inbound.register_verb("menu", lambda ctx, rec, token: _on_token(app, ctx, rec, token))
