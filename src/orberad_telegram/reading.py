"""The commands that only read: lists, one agent, its turns, status and limits."""

from __future__ import annotations

import difflib

from orberad_telegram import render, say
from orberad_telegram.app import Req
from orberad_telegram.chat import Reply, Tap

SHOWN_AT_ONCE = 10
TURNS_DEFAULT, TURNS_MAX = 3, 10
MENU_ROW = [("Menu", "v1|n|home")]
LISTED = "/agents lists them."
GONE = "That agent is gone."
PUSHED = "pushed"  # what the attached chat was told; no notification repeats it


def send_about(app, link, card, reply: Reply, kind: str = "about") -> int | None:
    """A message about one agent: a reply to it goes to that agent."""
    mid = app.chat.reply(link, reply)
    if mid is not None:
        app.told.add(link.device, mid, ref=card.ref, since=card.state_since, kind=kind)
    return mid


def mark_seen(app, link, card) -> None:
    """The person looked at it here: its notification is left as it is."""
    app.fleet.seen(card)
    app.told.close_ref(link.device, card.ref)


def agent_rows(cards, verb: str = "brief", **fields) -> list:
    """One button for each agent, two to a row."""
    buttons = [
        Tap(f"{render.glyph(c)} {c.name or c.sid}", verb, {**fields, "ref": c.ref}) for c in cards
    ]
    return [buttons[i : i + 2] for i in range(0, len(buttons), 2)]


def current(app, device: str) -> str:
    """The ref of the attached agent, else ""."""
    return app.memory.get(device, "attach") or ""


def replied(app, ctx) -> str:
    """The ref of the agent the replied-to message is about, else ""."""
    if not ctx.update.reply_to:
        return ""
    entry = app.told.by_mid(ctx.link.device, ctx.update.reply_to)
    return entry["ref"] if entry else ""


def not_found(app, name: str) -> str:
    """No agent has this name; the close ones."""
    names = [c.name or c.sid for c in app.fleet.cards()]
    close = difflib.get_close_matches(name, names, n=3)
    hint = f"Did you mean {', '.join(say.code(n, 40) for n in close)}?" if close else LISTED
    return f"No agent is called {say.code(name, 40)}. {hint}"


def _unnamed(req: Req, then: str, **fields):
    """As `pick` for a command without a name: the agent of the message replied to, the attached
    one or the only one; else the person chooses."""
    app = req.app
    ref = replied(app, req.ctx) or current(app, req.link.device)
    cards = [c for c in app.fleet.cards() if not ref or c.ref == ref]
    if len(cards) == 1:
        return cards[0], None
    if not cards:
        return None, Reply(GONE if ref else render.NOBODY)
    return None, Reply("Which agent?", agent_rows(cards[:SHOWN_AT_ONCE], then, **fields))


def pick(req: Req, then: str, name: str, **fields):
    """(card, None), or (None, the reply that says why or lets the person choose)."""
    name = name.lstrip("@#")
    if not name:
        return _unnamed(req, then, **fields)
    found = req.app.fleet.find(name)
    if len(found) == 1:
        return found[0], None
    if not found:
        return None, Reply(not_found(req.app, name))
    rows = [
        [Tap(f"{c.name or c.sid} on {c.host}", then, {**fields, "ref": c.ref})] for c in found[:8]
    ]
    return None, Reply(f"Several agents are called {say.code(name, 40)}. Which one?", rows)


def agents(req: Req) -> Reply:
    app = req.app
    cards = app.fleet.cards()
    text = render.render_agents(cards, app.voice, app.now())
    return Reply(text, [*agent_rows(cards[:SHOWN_AT_ONCE]), MENU_ROW])


def inbox(req: Req, offset: int = 0) -> Reply:
    app = req.app
    cards = [c for c in app.fleet.cards() if render.waiting_for_you(c)]
    page = cards[offset : offset + SHOWN_AT_ONCE] or cards[:SHOWN_AT_ONCE]
    rows = agent_rows(page)
    if len(cards) > offset + SHOWN_AT_ONCE:
        rows.append([Tap("More", "inbox", {"offset": offset + SHOWN_AT_ONCE})])
    return Reply(render.render_inbox(cards, app.voice, app.now()), [*rows, MENU_ROW])


def state_rows(card) -> list:
    """The buttons that fit what the agent is doing."""
    ref = {"ref": card.ref}
    rows = []
    if card.state in ("needs_permission", "waiting_input"):
        rows.append([Tap("Show what it asks", "prompt", ref)])
    if card.state == "limited":
        rows.append([Tap("Continue", "resume_one", ref)])
    rows.append([Tap("Turns", "turns", ref), Tap("Screen", "screen", ref)])
    if card.state != "dead":
        rows.append([Tap("Attach", "attach", ref)])
    return rows


def last_words(app, card) -> str:
    said = [
        t.text for t in app.fleet.turns(card.ref, 6) if t.role == "assistant" and t.text.strip()
    ]
    return said[-1] if said else ""


def brief(req: Req, card) -> None:
    app = req.app
    waits = render.call(card.attention) if card.state in render.NEEDS else ""
    last = "" if app.voice.names_only else last_words(app, card)
    text = render.render_brief(card, app.voice, app.now(), last=last, waits=waits)
    mark_seen(app, req.link, card)
    send_about(app, req.link, card, Reply(text, state_rows(card)))


def agent(req: Req) -> Reply | None:
    if not req.arg:
        return agents(req)
    card, reply = pick(req, "brief", req.arg.split()[0])
    return reply or brief(req, card)


def name_and_number(req: Req, default: int) -> tuple[str, int]:
    """What follows a command: "NAME 5", "NAME", "5" or nothing."""
    words = req.arg.split()
    if words and words[0].isdecimal() and not req.app.fleet.find(words[0]):
        words.insert(0, "")
    number = words[1] if len(words) > 1 else ""
    return (words[0] if words else ""), int(number) if number.isdecimal() else default


def turns(req: Req) -> Reply | str | None:
    if req.app.voice.names_only:
        return say.NAMES_ONLY
    name, count = name_and_number(req, TURNS_DEFAULT)
    count = min(max(count, 1), TURNS_MAX)
    card, reply = pick(req, "turns", name, count=count)
    return reply or show_turns(req, card, count)


def show_turns(req: Req, card, count: int = TURNS_DEFAULT) -> str | None:
    if req.app.voice.names_only:
        return say.NAMES_ONLY
    said = [t for t in req.app.fleet.turns(card.ref, 40) if t.text.strip()]
    text = render.render_turns(card, said[-count:], req.app.voice)
    mark_seen(req.app, req.link, card)
    send_about(req.app, req.link, card, Reply(text))
    return None


def status(req: Req) -> Reply:
    app = req.app
    snapshot = app.fleet.snapshot()
    cards = app.fleet.cards(snapshot)
    text = render.render_status(snapshot, cards, app.voice, app.now(), limits_text(app))
    return Reply(text, [MENU_ROW])


def limits_text(app) -> str:
    """ "" when the service `limits.windows` is not there."""
    service = app.service("limits.windows", ">=1,<2")
    if service is None:
        return ""
    try:
        return render.render_limits(service.snapshot(), app.voice, app.now())
    except Exception as error:  # another plugin's numbers must not take the status away
        app.log.warning("telegram: the limits were not read: %s", type(error).__name__)
        return ""


def limits(req: Req) -> str:
    if req.app.service("limits.windows", ">=1,<2") is None:
        return "No limits to show: the limits plugin is not installed."
    return limits_text(req.app) or "No limits known yet."


# -- buttons ---------------------------------------------------------------------------------------


def with_card(req: Req, ref: str, show) -> None:
    """Run `show(req, card)` for the agent of a tapped button and send what it says."""
    card = req.app.fleet.card(ref)
    req.ctx.toast("" if card else GONE)
    if card is None:
        return
    if reply := show(req, card):
        req.app.chat.reply(req.link, reply)


def register(app, inbound) -> None:
    def on_brief(ctx, record, token):
        with_card(Req(app, ctx), record["ref"], brief)

    def on_turns(ctx, record, token):
        count = record.get("count", TURNS_DEFAULT)
        with_card(Req(app, ctx), record["ref"], lambda req, card: show_turns(req, card, count))

    def on_inbox(ctx, record, token):
        ctx.toast()
        app.chat.reply(ctx.link, inbox(Req(app, ctx), record["offset"]))

    inbound.register_verb("brief", on_brief)
    inbound.register_verb("turns", on_turns)
    inbound.register_verb("inbox", on_inbox)
