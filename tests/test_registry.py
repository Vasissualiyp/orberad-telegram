"""actions.toml: what the bot can do is declared, checked, and never one of the page's actions."""

import copy
import re
from pathlib import Path

import pytest

import orberad_telegram
from orberad_telegram import registry
from orberad_telegram.registry import RegistryError, parse

ONLY_ON_THE_PAGE = ("kill", "delete", "force", "trust", "setting_core", "switch_model", "dismiss")
HELP = {"summary": "s", "usage": "u", "examples": ["e"]}
BASE = {
    "page": [{"id": "home", "title": "Start", "rows": [["build.run"]], **HELP}],
    "action": [{"id": "build.run", "label": "Build", "run": {"handler": "help:show"}, **HELP}],
}
SOURCE = Path(orberad_telegram.__file__).parent


def changed(section, field, value):
    data = copy.deepcopy(BASE)
    data[section][0][field] = value
    return data


def test_the_shipped_registry_is_valid_and_complete():
    reg = registry.load()
    assert "home" in reg.pages
    for entry in [*reg.pages.values(), *reg.actions.values()]:
        assert entry.summary and entry.usage and entry.examples, entry.id
    wanted = "agents inbox agent turns screen status limits attach detach new continue notify mute"
    for name in (*wanted.split(), "menu", "start", "help", "unpair"):
        assert reg.command(name), name


def test_every_button_fits_64_bytes():
    reg = registry.load()
    for page in reg.pages:
        assert len(f"v1|n|?{page}".encode()) <= 64
    for action in reg.actions:
        assert len(f"v1|a|{action}".encode()) <= 64


def test_every_handler_and_choice_source_exists():
    reg = registry.load()
    refs = [a.target for a in reg.actions.values() if a.kind == "handler"]
    for ref in [*refs, *registry.CHOICE_SOURCES.values()]:
        assert callable(registry.resolve_handler(ref)), ref


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (changed("action", "colour", 1), "unknown key 'colour'"),
        ({**BASE, "extra": []}, "unknown key 'extra'"),
        (changed("action", "run", {"handler": "help:show", "odd": 1}), "odd"),
        (changed("action", "args", [{"name": "q", "prompt": "p", "odd": 1}]), "odd"),
        (changed("action", "examples", []), "example"),
        (changed("action", "id", "a" * 41), "over 40"),
        (changed("page", "id", "h" * 21), "over 20"),
        (changed("page", "rows", [["missing"]]), "unknown id 'missing'"),
        (changed("action", "mutates", True), "must set confirm"),
        (changed("action", "run", {"slash": "/ping"}), "exactly one of"),
        ({**BASE, "action": BASE["action"] * 2}, "duplicate"),
    ],
)
def test_a_wrong_registry_is_refused(data, message):
    with pytest.raises(RegistryError, match=message):
        parse(data)


@pytest.mark.parametrize("word", [*ONLY_ON_THE_PAGE, "answer"])
def test_a_target_for_the_page_only_is_refused(word):
    with pytest.raises(RegistryError, match="never reachable"):
        parse(changed("action", "run", {"handler": f"fleet:{word}"}))


def test_no_command_action_or_button_verb_is_for_the_page_only():
    reg = registry.load()
    words = [w for a in reg.actions.values() for w in (a.id, a.command, a.target, *a.aliases)]
    sources = "\n".join(p.read_text() for p in sorted(SOURCE.glob("*.py")))
    words += re.findall(r'register_(?:verb|callback)\(\s*"([a-z_]+)"', sources)
    for word in words:
        assert not any(bad in word for bad in ONLY_ON_THE_PAGE), word


def test_the_only_acts_sent_to_core_are_send_seen_and_continue():
    sources = {p.name: p.read_text() for p in SOURCE.glob("*.py")}
    acts = [m for text in sources.values() for m in re.findall(r"\b_?act\((?!self)([^\n]*)", text)]
    named = [re.search(r'"(\w+)"', call).group(1) for call in acts if '"' in call]
    assert sorted(set(named)) == ["continue", "seen", "send"]
    # and nothing else reaches the backend's act
    for name, text in sources.items():
        assert name == "fleet.py" or ".act(" not in text, name


def test_the_command_menu_comes_from_the_registry():
    names = [c for c, _ in registry.load().menu_commands()]
    assert "new" in names and "menu" in names and len(names) == len(set(names))
