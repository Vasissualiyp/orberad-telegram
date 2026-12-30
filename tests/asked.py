"""Made-up prompts of agents, as core would give them to a channel."""

from __future__ import annotations

import hashlib

from agentctl_core.model.types import Option, Prompt, QuestionPart

from harness import stamp

SINCE = stamp(1_903_999_940.0)  # a minute before the clock of a test starts


def options(*labels) -> tuple:
    return tuple(Option(n, label) for n, label in enumerate(labels, 1))


def _prompt(kind: str, ref: str, text: str, **more) -> Prompt:
    fields = {"since": SINCE, "input": "", "options": (), "parts": (), "whole": True, **more}
    seen = repr((kind, ref, text, fields["input"], fields["options"], fields["parts"]))
    fields.setdefault("digest", hashlib.sha256(seen.encode()).hexdigest()[:32])
    name = ref.partition("/")[2]
    return Prompt(ref=ref, name=name, kind=kind, text=text, **fields)


def permission(ref="box1/linter", text="Run the tests?", **more) -> Prompt:
    more.setdefault("options", options("Yes", "Yes, always in this folder", "No"))
    more.setdefault("input", "pytest -q")
    return _prompt("permission", ref, text, **more)


def part(key="q0", text="Which file format?", **more) -> QuestionPart:
    more.setdefault("options", options("YAML", "TOML") if "kind" not in more else ())
    return QuestionPart(key, text, **more)


def question(*parts, ref="box1/linter", **more) -> Prompt:
    return _prompt("question", ref, "A question", parts=parts or (part(),), **more)
