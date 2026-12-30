"""The commands that read: lists, one agent, turns, status and limits; and names_only."""

import re

import pytest
from orberad.kernel.errors import Refused
from orberad.model.fleet import HostRow, Project

from fake_bot_api import plain_of as say_plain
from harness import AppWorld, card
from orberad_telegram import reading, render, say
from orberad_telegram.app import Req
from orberad_telegram.inbound import Ctx
from orberad_telegram.say import Voice
from orberad_telegram.update import Update

SECRET = "canaryword"  # stands for any text an agent wrote


class Limits:
    def snapshot(self):
        window = {"label": "5h", "used_percent": 96.0, "resets_at": 1_904_003_600.0}
        return {"tools": [{"label": "claude", "windows": [window]}]}


@pytest.fixture
def w(api, tmp_path):
    world = AppWorld(api, tmp_path, service={"limits.windows": Limits()})
    fill(world)
    return world


def fill(world):
    world.agent("linter", "needs_permission", attention=f"may I run {SECRET}", title="Fix the app")
    world.agent("parser", "working", host="box2", title=f"{SECRET} <tags> & links", project_id="p1")
    world.agent("runner", "done", unseen=True)
    world.agent("tester", "idle")
    world.backend.projects = (Project("p1", "demo-tools", "g"),)
    world.backend.hosts = (
        HostRow("box1", local=True),
        HostRow("box2", up=False, age_s=7200, error=f"{SECRET} unreachable"),
    )
    world.backend.say("box1/linter", "please check", f"tested the {SECRET} <i>early</i>")


def test_agents_come_in_groups_with_names_and_machines(w):
    w.says("/agents")
    text = w.last()
    assert text.index("Needs you") < text.index("Working") < text.index("Done, unseen")
    assert text.index("Done, unseen") < text.index("Recent")
    assert "1 needs you · 1 working · 1 done" in text
    for part in ("linter", "parser", "box2", "60s", "<tags> & links"):
        assert part in text
    assert len([b for b in w.buttons() if b != "Menu"]) == 4
    sent = w.api.calls("sendMessage")[-1]["fields"]["text"]
    assert "&lt;tags&gt; &amp; links" in sent


def test_the_inbox_is_what_waits_for_the_person(w):
    w.says("/inbox")
    assert "2 waiting" in w.last() and "tester" not in w.last()


def test_a_long_inbox_has_more(w):
    for n in range(12):
        w.agent(f"worker{n}", "waiting_input")
    w.says("/inbox")
    assert len(w.buttons()) == 12  # ten agents, More, Menu
    w.taps("More")
    assert "worker11" in " ".join(w.buttons())


def test_one_agent_shows_its_state_buttons_and_is_marked_seen(w):
    w.says("/agent runner")
    assert "runner" in w.last() and {"Turns", "Screen", "Attach"} <= set(w.buttons())
    assert [(a[0], a[1]) for a in w.backend.acts] == [("box1/runner", "seen")]
    assert w.backend.acts[0][3].human is False


@pytest.mark.parametrize("wanted", ["LINTER", "lin123", "box1/linter", "@linter"])
def test_an_agent_is_found_by_name_id_or_ref(w, wanted):
    w.says(f"/agent {wanted}")
    assert "needs permission" in w.last() and "Show what it asks" in w.buttons()


def test_two_agents_of_one_name_are_offered(w):
    w.agent("linter", "idle", host="box2")
    w.says("/agent linter")
    assert "Which one?" in w.last() and w.buttons() == ["linter on box1", "linter on box2"]
    w.taps("linter on box2")
    assert "idle" in w.last()


def test_turns_are_cut_to_the_number_asked(w):
    for n in range(12):
        w.backend.say("box1/linter", f"line {n:02}")
    w.says("/turns linter")
    assert w.last().count("line ") == 3
    w.says("/turns linter 99")
    assert w.last().count("\nline ") <= 10 and "<i>early</i>" not in w.api.calls("sendMessage")[-1]


def test_status_counts_projects_machines_and_limits(w):
    w.says("/status")
    text = w.last()
    for part in ("needs permission", "demo-tools · 1", "box2 does not answer, data 2h old"):
        assert part in text
    assert "96%" in text and "claude" in text


def test_limits_without_the_plugin(api, tmp_path):
    w = AppWorld(api, tmp_path)
    w.says("/limits")
    assert "not installed" in w.last()


def test_a_long_fleet_stays_one_message():
    many = [card(f"job{n}", "idle", title="x" * 110) for n in range(200)]
    text = render.render_agents(many, Voice(False), 0)
    assert say.units(text) <= 4000 and "more" in text


EVERY_COMMAND = [
    "/agents",
    "/inbox",
    "/agent linter",
    "/agent parser",
    "/turns linter",
    "/status",
    "/limits",
]


def test_names_only_sends_no_text_of_an_agent(api, tmp_path):
    w = AppWorld(api, tmp_path, names_only=True, service={"limits.windows": Limits()})
    fill(w)
    w.agent("tracer", "error", attention=SECRET, label=SECRET, task=SECRET, place=SECRET,
            branch=SECRET, model=SECRET)  # fmt: skip
    for command in [*EVERY_COMMAND, "/agent tracer"]:
        w.says(command)
    mid = next(m["mid"] for m in w.alice.messages() if "Turns" in w.buttons(m["mid"]))
    w.taps("Turns", mid)
    assert "names_only" in w.last()
    everything = w.api.everything()
    assert SECRET not in everything and "demo-tools" not in everything
    assert "linter" in everything and "box2" in everything
    assert not re.search(r"tested|early|Fix the app", everything)


def test_a_secret_in_an_agents_words_does_not_leave(w):
    token = "ghp_" + "a1B2" * 9
    w.backend.say("box1/linter", "go", f"the key is {token}")
    w.says("/turns linter")
    w.says("/agent linter")
    assert token not in w.api.everything()


def test_names_only_shows_no_turns_from_a_button_either(api, tmp_path):
    w = AppWorld(api, tmp_path, names_only=True)
    fill(w)
    req = Req(w.app, Ctx(Update(), w.link["alice"], w.app.chat))
    assert reading.show_turns(req, w.backend.cards["box1/linter"]) == say.NAMES_ONLY
    assert SECRET not in w.api.everything()


def test_nothing_to_list_is_said(api, tmp_path):
    w = AppWorld(api, tmp_path)
    for command, words in (
        ("/agents", "No agents running."),
        ("/status", "No agents running."),
        ("/inbox", "Inbox is empty"),
    ):
        w.says(command)
        assert words in w.last()


@pytest.mark.parametrize("command", ["/agent runner", "/turns runner", "/screen runner"])
def test_a_mark_that_fails_does_not_keep_the_text_back(w, command):
    w.backend.raises["seen"] = Refused("host_down", "box1 is away")
    w.backend.say("box1/runner", "go", "all packed")
    w.backend.screens["box1/runner"] = "all packed"
    count = w.count()
    w.says(command)
    assert w.count() == count + 1 and "all packed" in w.last()


@pytest.mark.parametrize("answer", [None, [], {"tools": [{"windows": [{"used_percent": "x"}]}]}])
def test_limits_that_fail_do_not_take_the_status_away(api, tmp_path, answer):
    class Broken:
        def snapshot(self):
            if answer is None:
                raise OSError("no file")
            return answer

    w = AppWorld(api, tmp_path, service={"limits.windows": Broken()})
    fill(w)
    w.says("/status")
    assert "needs permission" in w.last()
    w.says("/limits")
    assert w.last() == "No limits known yet."


def alone(api, tmp_path, *names, **conf):
    w = AppWorld(api, tmp_path, **conf)
    for name in names:
        w.agent(name, "idle")
        w.backend.screens[f"box1/{name}"] = f"screen of {name}"
        w.backend.say(f"box1/{name}", "go", f"{name} said one", "more", f"{name} said two")
    return w


COMMANDS = pytest.mark.parametrize("command", ["/turns", "/screen"])


@COMMANDS
def test_the_only_agent_needs_no_name(api, tmp_path, command):
    w = alone(api, tmp_path, "linter")
    w.says(command)
    assert "linter" in w.last() and "Which agent?" not in w.last()


@COMMANDS
def test_without_a_name_it_is_the_one_replied_to_or_attached(api, tmp_path, command):
    w = alone(api, tmp_path, "linter", "parser", "runner")
    w.says("/agent parser")
    about = w.alice.last()["mid"]
    w.says("/attach linter")
    w.says(command)
    assert "linter" in w.last()
    w.says(command, reply_to=about)
    assert "parser" in w.last() and "linter" not in w.last()


@COMMANDS
def test_without_a_name_several_are_offered(api, tmp_path, command):
    w = alone(api, tmp_path, "linter", "parser")
    w.says(command)
    assert w.last() == "Which agent?" and len(w.buttons()) == 2
    w.taps(next(b for b in w.buttons() if "parser" in b))
    assert "parser" in w.last()


@COMMANDS
def test_without_a_name_and_agent_it_says_so(api, tmp_path, command):
    w = alone(api, tmp_path)
    w.says(command)
    assert w.last() == "No agents running."


def test_a_number_alone_is_how_many(api, tmp_path):
    w = alone(api, tmp_path, "linter", "parser")
    w.says("/turns 1")
    w.taps(next(b for b in w.buttons() if "linter" in b))
    assert "said two" in w.last() and "said one" not in w.last()


def test_a_name_that_nobody_has_gets_the_close_ones(w):
    w.says("/turns lintr")
    assert w.last() == "No agent is called lintr. Did you mean linter?"
    w.says("/screen zzzz")
    assert w.last() == "No agent is called zzzz. /agents lists them."


@pytest.mark.parametrize(
    ("states", "words"),
    [
        (["idle"], "Agents · 1 agent"),
        (["idle", "idle"], "Agents · 2 agents"),
        (["error"], "1 needs you"),
        (["error", "error"], "2 need you"),
    ],
)
def test_one_agent_is_not_agents(states, words):
    cards = [card(f"job{n}", state) for n, state in enumerate(states)]
    assert say_plain(render.render_agents(cards, Voice(False), 0)).split("\n")[0].endswith(words)


@pytest.mark.parametrize(
    ("raw", "shown"),
    [
        ('Bash {"command": "pytest -q"}', "Bash: pytest -q"),
        ('Bash: {"command": "pytest -q", "timeout": 5}', "Bash: pytest -q"),
        ('Write {"file_path": "a.py", "content": "x"}', "Write: file_path=a.py content=x"),
        ('Bash {"command": "pytest', ""),
        ("Bash: pytest -q", "Bash: pytest -q"),
        ("use {braces} here", "use {braces} here"),
        ("", ""),
    ],
)
def test_the_call_of_a_tool_is_not_shown_as_json(raw, shown):
    for field in ("attention", "title", "label", "task"):
        found = render.title(card("linter", "error", **{field: raw}), Voice(False))
        assert say_plain(found) == shown


def test_no_message_shows_the_json_of_a_tool(w):
    w.agent("linter", "needs_permission", attention='Bash {"command": "pytest -q"}')
    for command in ("/agents", "/inbox", "/agent linter"):
        w.says(command)
        assert "Bash: pytest -q" in w.last() and '{"' not in w.last()
