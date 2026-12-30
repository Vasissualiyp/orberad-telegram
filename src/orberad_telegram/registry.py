"""Loader and validator of the declarative `actions.toml`.

Schema (unknown keys are rejected everywhere):

* ``[[page]]``   id (<= 20 bytes), title, rows (lists of action or page ids), optional label and
  topic, plus the help fields ``summary``, ``usage``, ``examples``.
* ``[[action]]`` id (<= 40 bytes), label, ``run`` = ``{handler="module:function"}`` (a module of
  this package) or ``{page="id"}``, optional ``command`` (typed as /command), ``aliases``,
  ``args`` (``name``, ``prompt``, ``choices_from``, ``default``), ``confirm``, ``mutates``,
  ``menu`` (listed in the bot's command menu), ``topic``, and the help fields.
* ``[[topic]]``  id, title, intro, items (action or page ids), optional ``generated``.

Everything a stateless button carries is ``v1|a|<action id>`` or ``v1|n|<page id>`` (<= 64 bytes,
checked here); anything longer lives behind a token.
"""

from __future__ import annotations

import functools
import importlib
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_PATH = Path(__file__).with_name("actions.toml")
ACTION_ID_MAX = 40
PAGE_ID_MAX = 20
_ID_RE = re.compile(r"[a-z0-9][a-z0-9._-]*")
_HANDLER_RE = re.compile(r"[a-z_]+:[a-z_]+")
# never reachable from a chat: these are for the page
_FORBIDDEN = re.compile(r"(kill|delete|trust|force|setting_core|switch_model|dismiss|answer)", re.I)
CHOICE_SOURCES = {"places": "newagent:places", "kinds": "newagent:kinds"}

_PAGE_KEYS = {"id", "title", "label", "rows", "topic", "summary", "usage", "examples"}
_ACTION_KEYS = {
    "id",
    "label",
    "run",
    "command",
    "aliases",
    "args",
    "confirm",
    "mutates",
    "menu",
    "topic",
    "summary",
    "usage",
    "examples",
}
_TOPIC_KEYS = {"id", "title", "intro", "items", "generated"}
_ARG_KEYS = {"name", "prompt", "choices_from", "default"}
_RUN_KEYS = {"handler", "page"}


class RegistryError(ValueError):
    """The registry is invalid; the message lists every problem found."""


@dataclass(frozen=True)
class Arg:
    name: str
    prompt: str = ""
    choices_from: str = ""
    default: str | None = None


@dataclass(frozen=True)
class Action:
    id: str
    label: str
    kind: str  # "handler" | "page"
    target: str  # "module:function" | page id
    summary: str
    usage: str
    examples: tuple
    command: str = ""
    aliases: tuple = ()
    args: tuple = ()
    confirm: bool = False
    mutates: bool = False
    menu: bool = False
    topic: str = ""


@dataclass(frozen=True)
class Page:
    id: str
    title: str
    rows: tuple
    summary: str
    usage: str
    examples: tuple
    label: str = ""
    topic: str = ""


@dataclass(frozen=True)
class Topic:
    id: str
    title: str
    intro: str
    items: tuple
    generated: bool = False


@dataclass
class Registry:
    pages: dict = field(default_factory=dict)
    actions: dict = field(default_factory=dict)
    topics: dict = field(default_factory=dict)

    def entry(self, ident: str):
        return self.pages.get(ident) or self.actions.get(ident)

    def command(self, name: str) -> Action | None:
        """The action typed as /name or one of its aliases."""
        for a in self.actions.values():
            if a.command and name in (a.command, *a.aliases):
                return a
        return None

    def parents(self) -> dict:
        """page id -> first page that lists it (for Back)."""
        out: dict = {}
        for page in self.pages.values():
            for row in page.rows:
                for ident in row:
                    if ident in self.pages and ident not in out and ident != page.id:
                        out[ident] = page.id
        return out

    def menu_commands(self) -> list:
        """[(command, description)] of actions with ``menu = true``."""
        return [(a.command, a.summary) for a in self.actions.values() if a.menu and a.command]


def _strs(value, what: str, errs: list) -> tuple:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        errs.append(f"{what}: must be a list of non-empty strings")
        return ()
    return tuple(value)


def _unknown(table: dict, allowed: set, what: str, errs: list) -> None:
    for key in sorted(set(table) - allowed):
        errs.append(f"{what}: unknown key {key!r}")


def _help_fields(table: dict, what: str, errs: list) -> tuple:
    summary, usage = table.get("summary"), table.get("usage")
    for name, v in (("summary", summary), ("usage", usage)):
        if not isinstance(v, str) or not v.strip():
            errs.append(f"{what}: {name} is required")
    ex = _strs(table.get("examples", []), f"{what}: examples", errs)
    if not ex:
        errs.append(f"{what}: at least one example is required")
    return (summary or "", usage or "", ex)


def _check_id(ident, limit: int, what: str, errs: list) -> None:
    if not isinstance(ident, str) or not _ID_RE.fullmatch(ident):
        errs.append(f"{what}: bad id {ident!r}")
    elif len(ident.encode()) > limit:
        errs.append(f"{what}: id {ident!r} over {limit} bytes")


def _parse_arg(raw, what: str, errs: list) -> Arg | None:
    if not isinstance(raw, dict):
        errs.append(f"{what}: arg must be a table")
        return None
    _unknown(raw, _ARG_KEYS, what, errs)
    name = raw.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", name):
        errs.append(f"{what}: bad arg name {name!r}")
        return None
    src = raw.get("choices_from", "")
    if src and src not in CHOICE_SOURCES:
        errs.append(f"{what}.{name}: unknown choices_from {src!r}")
    if raw.get("default") is None and not (raw.get("prompt") or src):
        errs.append(f"{what}.{name}: needs a prompt, choices or a default")
    default = None if raw.get("default") is None else str(raw["default"])
    return Arg(name, str(raw.get("prompt", "")), src, default)


def _parse_run(run, what: str, errs: list) -> tuple[str, str]:
    if not isinstance(run, dict):
        errs.append(f"{what}: run must be a table")
        return "", ""
    _unknown(run, _RUN_KEYS, f"{what}.run", errs)
    kinds = [k for k in ("handler", "page") if k in run]
    if len(kinds) != 1:
        errs.append(f"{what}.run: exactly one of handler/page")
        return "", ""
    kind, target = kinds[0], str(run[kinds[0]])
    if kind == "handler" and not _HANDLER_RE.fullmatch(target):
        errs.append(f"{what}.run: handler must be 'module:function'")
    if _FORBIDDEN.search(target):
        errs.append(f"{what}: {target} is never reachable from a chat")
    return kind, target


def _parse_action(t: dict, errs: list) -> Action | None:
    what = f"action {t.get('id')!r}"
    _unknown(t, _ACTION_KEYS, what, errs)
    n0 = len(errs)
    _check_id(t.get("id"), ACTION_ID_MAX, what, errs)
    if not isinstance(t.get("label"), str) or not t["label"].strip():
        errs.append(f"{what}: label is required")
    kind, target = _parse_run(t.get("run"), what, errs)
    args = tuple(a for a in (_parse_arg(r, what, errs) for r in t.get("args", [])) if a)
    if len({a.name for a in args}) != len(args):
        errs.append(f"{what}: duplicate arg names")
    mutates, confirm = bool(t.get("mutates", False)), t.get("confirm", False)
    if not isinstance(confirm, bool):
        errs.append(f"{what}: confirm must be true or false")
    if mutates and not confirm:
        errs.append(f"{what}: a mutating action must set confirm")
    command = str(t.get("command", ""))
    aliases = _strs(t["aliases"], f"{what}.aliases", errs) if "aliases" in t else ()
    for name in (command, *aliases):
        if name and not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name):
            errs.append(f"{what}: bad command {name!r}")
    summary, usage, examples = _help_fields(t, what, errs)
    if len(errs) > n0:
        return None
    return Action(
        t["id"],
        t["label"],
        kind,
        target,
        summary,
        usage,
        examples,
        command,
        aliases,
        args,
        confirm,
        mutates,
        bool(t.get("menu")),
        str(t.get("topic", "")),
    )


def _parse_page(t: dict, errs: list) -> Page | None:
    what = f"page {t.get('id')!r}"
    _unknown(t, _PAGE_KEYS, what, errs)
    n0 = len(errs)
    _check_id(t.get("id"), PAGE_ID_MAX, what, errs)
    if not isinstance(t.get("title"), str) or not t["title"].strip():
        errs.append(f"{what}: title is required")
    rows = t.get("rows", [])
    if not isinstance(rows, list) or not all(
        isinstance(r, list) and all(isinstance(i, str) for i in r) for r in rows
    ):
        errs.append(f"{what}: rows must be a list of lists of ids")
        rows = []
    if not rows:
        errs.append(f"{what}: no rows")
    summary, usage, examples = _help_fields(t, what, errs)
    if len(errs) > n0:
        return None
    label = str(t.get("label") or t["title"])
    return Page(
        t["id"],
        t["title"],
        tuple(tuple(r) for r in rows),
        summary,
        usage,
        examples,
        label,
        str(t.get("topic", "")),
    )


def _parse_topic(t: dict, errs: list) -> Topic | None:
    what = f"topic {t.get('id')!r}"
    _unknown(t, _TOPIC_KEYS, what, errs)
    n0 = len(errs)
    _check_id(t.get("id"), ACTION_ID_MAX, what, errs)
    for k in ("title", "intro"):
        if not isinstance(t.get(k), str) or not t[k].strip():
            errs.append(f"{what}: {k} is required")
    items = tuple(t.get("items", []))
    if not all(isinstance(i, str) for i in items):
        errs.append(f"{what}.items: must be a list of ids")
    if len(errs) > n0:
        return None
    return Topic(t["id"], t["title"], t["intro"].strip(), items, bool(t.get("generated")))


def _collect(data: dict, key: str, parse_one: Callable, into: dict, errs: list, *, also=()) -> None:
    for table in data.get(key, []):
        found = parse_one(table, errs)
        if found:
            if found.id in into or any(found.id in other for other in also):
                errs.append(f"{key} {found.id!r}: duplicate id")
            into[found.id] = found


def _check_links(reg: Registry, errs: list) -> None:
    """Every id that is named exists."""
    commands: set[str] = set()
    for a in reg.actions.values():
        if a.kind == "page" and a.target not in reg.pages:
            errs.append(f"action {a.id!r}: run.page {a.target!r} does not exist")
        if a.topic and a.topic not in reg.topics:
            errs.append(f"action {a.id!r}: unknown topic {a.topic!r}")
        for name in (a.command, *a.aliases):
            if name and name in commands:
                errs.append(f"action {a.id!r}: /{name} is taken")
            commands.add(name)
    for p in reg.pages.values():
        for row in p.rows:
            if not row or len(row) > 4:
                errs.append(f"page {p.id!r}: each row needs 1-4 buttons")
            for ident in row:
                if ident not in reg.pages and ident not in reg.actions:
                    errs.append(f"page {p.id!r}: unknown id {ident!r}")
        if p.topic and p.topic not in reg.topics:
            errs.append(f"page {p.id!r}: unknown topic {p.topic!r}")
    for tp in reg.topics.values():
        for item in tp.items:
            if item not in reg.pages and item not in reg.actions:
                errs.append(f"topic {tp.id!r}: unknown item {item!r}")


def parse(data: dict) -> Registry:
    """Validate a decoded TOML document."""
    errs: list[str] = []
    _unknown(data, {"page", "action", "topic"}, "registry", errs)
    reg = Registry()
    _collect(data, "action", _parse_action, reg.actions, errs)
    _collect(data, "page", _parse_page, reg.pages, errs, also=(reg.actions,))
    _collect(data, "topic", _parse_topic, reg.topics, errs)
    if "home" not in reg.pages:
        errs.append("registry: a page with id 'home' is required")
    _check_links(reg, errs)
    if errs:
        raise RegistryError("invalid actions.toml:\n  " + "\n  ".join(errs))
    return reg


def load(path: Path | None = None) -> Registry:
    with open(path or DEFAULT_PATH, "rb") as fh:
        try:
            data = tomllib.load(fh)
        except tomllib.TOMLDecodeError as exc:
            raise RegistryError(f"actions.toml: {exc}") from None
    return parse(data)


@functools.cache
def get() -> Registry:
    return load()


def resolve_handler(ref: str) -> Callable:
    module, _, name = ref.partition(":")
    return getattr(importlib.import_module(f"orberad_telegram.{module}"), name)
