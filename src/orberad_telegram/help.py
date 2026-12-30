"""Built-in help, made from `actions.toml` alone: a new command is documented when it exists.

``help_view(arg, page)`` is the one renderer. Buttons are ``v1|h|<kind>:<key>:<page>`` (kind ``i``
index, ``all``, ``t`` topic, ``c`` command, ``a`` action or page): stateless lookups, so they never
expire.
"""

from __future__ import annotations

import difflib

from orberad_telegram import registry, render, say
from orberad_telegram.app import Req
from orberad_telegram.chat import Reply

LIMIT = 3900  # UTF-16 units per page; Telegram's cap is 4096
SUGGEST_CUTOFF = 0.6
CB = "v1|h|"
ITEM_BUTTONS = 9
_esc = say.esc


def _code(s) -> str:
    return f"<code>{_esc(str(s))}</code>"


def _commands(reg) -> list:
    return [a for a in reg.actions.values() if a.command]


# -- lookup


def suggest(word: str, reg, n: int = 3) -> list:
    """Close commands for a mistyped one: ['/status']."""
    names = [name for a in _commands(reg) for name in (a.command, *a.aliases)]
    hits = difflib.get_close_matches(word.lstrip("/").lower(), names, n=n, cutoff=SUGGEST_CUTOFF)
    return [f"/{h}" for h in hits]


def unknown_hint(name: str, reg) -> str:
    """Plain text for an unknown command, with a did-you-mean when one is close."""
    hits = suggest(name, reg, n=1)
    hint = f"Unknown command /{say.cut(say.one_line(name.lstrip('/')), 32)}."
    if hits:
        hint += " Did you mean " + hits[0] + "?"
    return hint + " Send /help for the list."


def resolve(arg: str, reg) -> tuple:
    """-> (kind, key): i index, all, c command, t topic, a action or page, x unknown."""
    word = (arg or "").strip()
    low = word.lower()
    if low.startswith("topic "):
        word = low = low[6:].strip()
    if not low:
        return "i", ""
    if low in ("all", "commands", "list"):
        return "all", ""
    if low.startswith("/") and (found := reg.command(low[1:])):
        return "c", found.command
    if low in reg.topics:
        return "t", low
    if found := reg.command(low):
        return "c", found.command
    if low in reg.actions or low in reg.pages:
        return "a", low
    return "x", word


# -- pagination


def paginate(lines: list, limit: int | None = None) -> list:
    limit = limit or LIMIT
    pages, cur, size = [], [], 0
    for line in lines:
        w = say.units(line) + 1
        if cur and size + w > limit:
            pages.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += w
    if cur:
        pages.append("\n".join(cur))
    return pages or [""]


def _payload(kind: str, key: str, page: int) -> str:
    return f"{CB}{kind}:{key}:{page}"


def _nav_row(kind: str, key: str, page: int, total: int) -> list:
    if total <= 1:
        return []
    row = []
    if page > 0:
        row.append(("◀", _payload(kind, key, page - 1)))
    row.append((f"{page + 1}/{total}", _payload(kind, key, page)))
    if page < total - 1:
        row.append(("▶", _payload(kind, key, page + 1)))
    return [row]


# -- body builders (-> (lines, extra button rows))


def _index(reg) -> tuple:
    lines = ["<b>Help</b> · <i>reply to an agent's message, or write @name, to write to it</i>", ""]
    lines.append(" ".join("/" + a.command for a in _commands(reg)))
    lines.append("")
    lines.append("<code>/help &lt;command&gt;</code> or <code>/help &lt;topic&gt;</code>")
    lines.append("<b>Topics</b>: " + " ".join(_code(t) for t in reg.topics))
    lines.append("")
    lines.append(_esc("Stopping, removing or trusting anything is done on the page."))
    items = [(t.title, _payload("t", t.id, 0)) for t in reg.topics.values()]
    rows = [items[i : i + 2] for i in range(0, len(items), 2)]
    rows.append([("All commands", _payload("all", "", 0))])
    return lines, rows


def _all_commands(reg) -> tuple:
    lines = ["<b>All commands</b>"]
    lines += [f"{_code(a.usage)} <i>{_esc(a.summary)}</i>" for a in _commands(reg)]
    return lines, []


def _topic_row(reg, topic: str) -> list:
    return [[(reg.topics[topic].title, _payload("t", topic, 0))]] if topic in reg.topics else []


def _examples(entry) -> list:
    body = "\n".join(_esc(x) for x in entry.examples)
    return ["", "<b>Examples</b>", f"<pre>{body}</pre>"]


def _command(action, reg) -> tuple:
    lines = [f"<b>{_code(action.usage)}</b>", f"<i>{_esc(action.summary)}</i>"]
    if action.aliases:
        lines.append("<b>Also</b>: " + " ".join("/" + a for a in action.aliases))
    if action.args:
        lines.append("<b>Asks for</b>")
        lines += [f"• {_esc(a.prompt or a.name)}" for a in action.args]
    if action.confirm:
        lines.append("<i>Asks for confirmation before running.</i>")
    lines += _examples(action)
    return lines, _topic_row(reg, action.topic)


def _entry(ident: str, reg) -> tuple:
    e = reg.entry(ident)
    if ident not in reg.pages:
        lines = [f"<b>{_esc(e.label)}</b>", f"<i>{_esc(e.summary)}</i>", ""]
        lines.append(f"<b>Usage</b>: {_code(e.usage)}")
        return [*lines, *_examples(e)], _topic_row(reg, e.topic)
    lines = [f"<b>{_esc(e.title)}</b>", f"<i>{_esc(e.summary)}</i>", ""]
    lines.append(f"<b>Usage</b>: {_code(e.usage)}")
    lines += ["", "<b>Buttons</b>"]
    for child in (reg.entry(i) for row in e.rows for i in row):
        lines.append(f"• <b>{_esc(child.label)}</b> <i>{_esc(child.summary)}</i>")
    return [*lines, *_examples(e)], _topic_row(reg, e.topic)


def _states_body() -> list:
    return [
        f"{render.GLYPHS[state]} <b>{render.WORDS.get(state, 'stale')}</b>: {_esc(meaning)}"
        for state, meaning in render.MEANINGS.items()
    ]


def _topic(topic, reg) -> tuple:
    lines = [f"<b>{_esc(topic.title)}</b>", f"<i>{_esc(topic.intro)}</i>", ""]
    if topic.generated:
        lines += _states_body()
    buttons = []
    for ident in topic.items:
        e = reg.entry(ident)
        usage = _code(e.usage)
        lines.append(f"{usage}: {_esc(e.summary)}")
        kind, key = ("c", e.command) if getattr(e, "command", "") else ("a", ident)
        buttons.append((e.label, _payload(kind, key, 0)))
    buttons = buttons[:ITEM_BUTTONS]
    return lines, [buttons[i : i + 3] for i in range(0, len(buttons), 3)]


def _unknown(word: str, reg) -> tuple:
    hits = suggest(word, reg)
    text = f"No help for {_code(say.cut(say.one_line(word), 32))}."
    if hits:
        text += " Did you mean " + " or ".join(hits) + "?"
    text += " Send /help for the list."
    rows = [[(h, _payload("c", h[1:], 0))] for h in hits]
    return [text], rows


def _footer(kind: str) -> list:
    foot = [] if kind == "i" else [("⬅ Help", _payload("i", "", 0))]
    foot.append(("Menu", "v1|n|home"))
    return foot


def _build(kind: str, key: str, reg) -> tuple:
    if kind == "i":
        return _index(reg)
    if kind == "all":
        return _all_commands(reg)
    if kind == "c":
        return _command(reg.command(key), reg)
    if kind == "t":
        return _topic(reg.topics[key], reg)
    if kind == "a":
        return _entry(key, reg)
    return _unknown(key, reg)


def _view(kind: str, key: str, page: int, reg) -> Reply:
    lines, rows = _build(kind, key, reg)
    pages = paginate(lines)
    page = max(0, min(page, len(pages) - 1))
    return Reply(pages[page], [*rows, *_nav_row(kind, key, page, len(pages)), _footer(kind)])


def help_view(arg: str = "", page: int = 0, reg=None) -> Reply:
    reg = reg or registry.get()
    return _view(*resolve(arg, reg), page, reg)


def page_help_view(page_id: str, reg=None) -> Reply:
    """The "?" button of a menu page: its topic (or its own entry) with Back to the page."""
    reg = reg or registry.get()
    page = reg.pages[page_id]
    if page.topic in reg.topics:
        lines, rows = _topic(reg.topics[page.topic], reg)
        lines = [f"<b>{_esc(page.title)}</b> · <i>{_esc(page.summary)}</i>", "", *lines]
    else:
        lines, rows = _entry(page_id, reg)
    back = [("⬅ Back", f"v1|n|{page_id}"), ("Menu", "v1|n|home")]
    return Reply(paginate(lines)[0], [*rows, back])


def show(req: Req) -> Reply:
    return help_view(req.arg)


def known(kind: str, key: str, reg) -> bool:
    if kind == "c":
        return reg.command(key) is not None
    if kind == "t":
        return key in reg.topics
    if kind == "a":
        return reg.entry(key) is not None
    return kind in ("i", "all")


def register(app, inbound) -> None:
    def on_help(ctx, payload: str) -> None:
        """``v1|h|<kind>:<key>:<page>``: edit the message in place."""
        reg = registry.get()
        head, _, page = payload.rpartition(":")
        kind, _, key = head.partition(":")
        if not page.isdecimal() or not known(kind, key, reg):
            ctx.toast("This button has expired.", True)
            return
        ctx.toast()
        reply = _view(kind, key, int(page), reg)
        app.chat.edit(ctx.link, ctx.update.message_id, reply.html, reply.rows)

    inbound.register_callback("h", on_help)
