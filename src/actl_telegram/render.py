"""Lists and summaries of agents as Telegram HTML.

Takes core's cards. Everything an agent or a person wrote goes through `say`.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime

from agentctl_core.kernel.text import plain

from actl_telegram import say
from actl_telegram.say import Voice

NOBODY = "No agents running."
LIMIT = 3900  # Telegram caps a message at 4096; leave room
GLYPHS = {
    "working": "🔨",
    "background": "⏳",
    "needs_permission": "🔐",
    "waiting_input": "❓",
    "error": "❌",
    "done": "✅",
    "idle": "💤",
    "limited": "🪫",
    "dead": "💀",
    "stale": "🧊",
}
WORDS = {
    "working": "working",
    "background": "background job",
    "needs_permission": "needs permission",
    "waiting_input": "asks you",
    "error": "error",
    "done": "done",
    "idle": "idle",
    "limited": "at its limit",
    "dead": "ended",
}
MEANINGS = {
    "needs_permission": "blocked on a permission prompt; only its buttons answer it",
    "waiting_input": "asked a question and waits for the answer",
    "error": "stopped on an error",
    "working": "working right now",
    "background": "waiting on a background job",
    "limited": "hit its usage limit; /continue once the limit resets",
    "done": "finished; the result is waiting for you",
    "idle": "idle at its prompt",
    "dead": "its session is gone",
    "stale": "its machine has not answered lately",
}
_CALL = re.compile(r"([\w.-]{1,80}):? (\{\s*\".*)", re.S)
NEEDS = ("needs_permission", "waiting_input", "error", "limited")
GROUPS = (("Needs you", "🚨"), ("Working", "⚙️"), ("Done, unseen", "✅"), ("Recent", "🕘"))


def word(card) -> str:
    return WORDS.get(card.word, "unknown")


def glyph(card) -> str:
    return GLYPHS.get(card.word, "•")


def group_of(card) -> str:
    if card.state in NEEDS:
        return "Needs you"
    if card.state == "working" or card.word == "background":
        return "Working"
    return "Done, unseen" if card.unseen else "Recent"


def age(since: str, now: float) -> str:
    try:
        secs = now - datetime.fromisoformat(since).timestamp()
    except (TypeError, ValueError):
        return ""
    return span(secs) if secs >= 0 else ""


def span(secs: float) -> str:
    if secs < 90:
        return f"{int(secs)}s"
    if secs < 5400:
        return f"{int(secs // 60)}m"
    if secs < 129600:
        return f"{int(secs // 3600)}h"
    return f"{int(secs // 86400)}d"


def when(epoch: float, now: float) -> str:
    """A time of this computer's zone; the weekday when it is not within a day."""
    try:
        local = time.localtime(epoch)
    except (OverflowError, OSError, ValueError):
        return "?"
    return time.strftime("%H:%M" if abs(epoch - now) < 72000 else "%a %H:%M", local)


def head(card, now: float) -> str:
    """glyph name · state · how long · machine"""
    bits = [f"{glyph(card)} {say.name(card)}", word(card), age(card.state_since, now)]
    bits.append(say.code(card.host, 40))
    if card.host_stale:
        bits.append("not answering")
    return " · ".join(b for b in bits if b)


def call(text: str) -> str:
    """`text`, or "Bash: pytest -q" when it is a tool and the JSON of its input; "" when that JSON
    was cut."""
    found = _CALL.fullmatch(text.strip())
    if not found:
        return text
    try:
        given = json.loads(found[2])
    except (ValueError, RecursionError):
        return ""
    words = given.get("command") or " ".join(f"{k}={plain(v)}" for k, v in given.items())
    return f"{found[1]}: {plain(words)}"


def topic(card) -> str:
    """The person's own words for it, else its title or its task."""
    return next(filter(None, map(call, (card.label or "", card.title, card.task))), "")


def title(card, voice: Voice, limit: int = 110) -> str:
    """What it is about: the question for a blocked agent, else its title."""
    text = call(card.attention) if card.state in NEEDS else ""
    return voice.line(text or topic(card), limit)


def entry(card, voice: Voice, now: float) -> str:
    about = title(card, voice)
    return f"{head(card, now)}\n   {about}" if about else head(card, now)


def fit(parts: list[str], tail: str = "", limit: int = LIMIT) -> str:
    """The parts that fit in one message, with how many were left out."""
    kept, size = [], say.units(tail) + 40
    for i, part in enumerate(parts):
        size += say.units(part) + 1
        if size > limit:
            kept.append(f"… and {len(parts) - i} more")
            break
        kept.append(part)
    return "\n".join([*kept, *([tail] if tail else [])])


def number(n: int, more: str = "") -> str:
    """ "1 agent" or "3 more agents"."""
    return f"{n} {more}agent{'' if n == 1 else 's'}"


def render_agents(cards, voice: Voice, now: float) -> str:
    if not cards:
        return NOBODY
    groups = {name: [c for c in cards if group_of(c) == name] for name, _ in GROUPS}
    needs = "needs you" if len(groups["Needs you"]) == 1 else "need you"
    counts = (("Needs you", needs), ("Working", "working"), ("Done, unseen", "done"))
    bits = [f"{len(groups[g])} {text}" for g, text in counts if groups[g]]
    parts = [f"<b>Agents</b> · {' · '.join(bits) or number(len(cards))}"]
    for group, icon in GROUPS:
        if groups[group]:
            parts += ["", f"<b>{icon} {group}</b> ({len(groups[group])})"]
            parts += [entry(c, voice, now) for c in groups[group]]
    return fit(parts)


def waiting_for_you(card) -> bool:
    return card.state in NEEDS or card.unseen


def render_inbox(cards, voice: Voice, now: float) -> str:
    if not cards:
        return "Inbox is empty: nothing needs you."
    parts = [f"<b>Inbox</b> · {len(cards)} waiting for you", ""]
    return fit(parts + [entry(c, voice, now) for c in cards])


def _bar(pct: float, width: int = 10) -> str:
    filled = max(0, min(width, round(pct / 100 * width)))
    return "▓" * filled + "░" * (width - filled)


def render_limits(snapshot: dict, voice: Voice, now: float) -> str:
    """The shape of the service `limits.windows`: tools, each with its windows."""
    lines = []
    for tool in snapshot.get("tools") or []:
        parts = []
        for window in tool.get("windows") or []:
            label = say.esc(say.cut(say.one_line(window.get("label")), 12))
            if window.get("reset"):
                parts.append(f"{label} reset")
                continue
            pct = float(window.get("used_percent") or 0)
            resets = float(window.get("resets_at") or 0)
            back = f" resets {when(resets, now)}" if resets else ""
            parts.append(f"{label} {_bar(pct)} {pct:.0f}%{back}")
        failed = voice.line(tool.get("error"), 80)
        if parts or failed:
            stale = " (old numbers)" if tool.get("stale") else ""
            text = "  ".join(parts) or failed
            lines.append(f"<b>{say.esc(say.one_line(tool.get('label')))}</b>{stale}  {text}")
    return "\n".join(lines)


def _offline(hosts, voice: Voice) -> list[str]:
    out = []
    for host in hosts:
        if host.up and not host.stale:
            continue
        seen = f", data {span(host.age_s)} old" if host.age_s else ""
        why = voice.line(host.error, 70)
        out.append(
            f"⚠️ {say.code(host.name, 40)} does not answer{seen}" + (f": {why}" if why else "")
        )
    return out


def render_status(fleet, cards, voice: Voice, now: float, limits: str = "") -> str:
    counts: dict[str, int] = {}
    for card in cards:
        counts[card.word] = counts.get(card.word, 0) + 1
    totals = [f"{GLYPHS.get(w, '•')} {counts[w]} {WORDS[w]}" for w in WORDS if w in counts]
    parts = ["<b>Status</b>", " · ".join(totals) or NOBODY]
    if not voice.names_only:  # a project is named after its folder
        live: dict[str, int] = {}
        for card in cards:
            if card.project_id:
                live[card.project_id] = live.get(card.project_id, 0) + 1
        named = [(voice.line(p.name, 40), live[p.id]) for p in fleet.projects if p.id in live]
        if named:
            parts += ["", "<b>Projects</b>", *[f"{name} · {n}" for name, n in named[:15] if name]]
    if offline := _offline(fleet.hosts, voice):
        parts += ["", *offline]
    return fit(parts, f"\n{limits}" if limits else "")


def render_brief(card, voice: Voice, now: float, *, last: str = "", waits: str = "") -> str:
    parts = [head(card, now)]
    place = [voice.line(value, 60) for value in (card.place, card.branch, card.model)]
    if any(place):
        parts.append(" · ".join(p for p in place if p))
    if about := voice.line(topic(card), 200):
        parts.append(about)
    if waits and (block := voice.block(waits, 900, show=True)):
        parts += ["", "Waits for:", block]
    if card.state == "limited" and card.limit and card.limit.reset_at:
        parts.append(f"The limit ends {when(card.limit.reset_at, now)}.")
    if block := voice.block(last, 1500):
        parts += ["", "Last words:", block]
    return "\n".join(parts)


def render_turns(card, turns, voice: Voice) -> str:
    said = [t for t in turns if t.text.strip() and t.role in ("user", "assistant")]
    if not said:
        return f"{say.name(card)} has said nothing yet."
    share = max(300, (LIMIT - 200) // len(said))
    blocks = []
    for turn in said:
        who = "You" if turn.role == "user" else "Agent"
        blocks.append(f"<b>{who}</b>\n{voice.block(turn.text, share)}")
    return "\n".join([f"{say.name(card)}, last turns", *blocks])
