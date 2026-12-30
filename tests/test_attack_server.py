"""Attacks on a real server: a stranger, an agent, a changed file, names and the token.

The other attacks of a chat (groups, replayed and made-up buttons, markup in a prompt, a broken
Bot API) are in the tests of the parts they aim at.
"""

import json
import shutil

import pytest
from orberad.testing import web

from fake_bot_api import BOB
from realserver import serving, until

pytestmark = pytest.mark.integration

CANARY = "canarywordcanaryword"


@pytest.fixture
def chat(api, tmp_path, tmux_socket, real_tmux_bin):
    with serving(tmp_path, api, real_tmux_bin) as made:
        yield made


def plugin_files(chat) -> dict:
    folder = chat.paths.state_dir / "plugins" / "telegram"
    return {name: folder / f"{name}.json" for name in ("chats", "told", "poll", "status")}


def test_a_stranger_guessing_codes_gets_silence_and_locks_only_chat_codes(chat):
    chat.link()
    code = chat.code()
    for letter in "ABCDEFGHJKLM":
        chat.api.bob.says(f"/pair AAAA222{letter}")
    chat.api.bob.says(f"/start {code}")  # too late: the channel is locked
    chat.says("/status")  # the linked chat goes on
    chat.wait_message("Status")
    assert chat.api.sent_to(BOB) == []
    assert len(chat.status()["chats"]) == 1
    link = chat.post("/api/pair", {"via": "click"})["link"]  # browser pairing is untouched
    assert web.pair(chat.server.url, link)


def test_an_agent_is_refused_and_a_hidden_process_gets_a_link_that_cannot_answer(chat):
    chat.running()
    refused = chat.orberad("telegram", "pair", env={"ORBERAD_AGENT": "box1/linter"})
    assert "Code:" not in refused and "agent" in refused.lower()
    made = chat.orberad("telegram", "pair")
    code = made.split("Code: ")[1].split()[0]
    chat.says(f"/pair {code}")
    chat.wait_message("This chat is linked")
    (linked,) = chat.status()["chats"]
    assert linked["answers"] is False
    ref = chat.asking()
    told = chat.wait_message("asks for permission")
    assert "command line" in told["plain"] and "1 Yes" not in chat.alice.buttons(told["mid"])
    chat.still_asks(ref)


def test_editing_the_plugins_files_answers_nothing_and_writes_to_nobody_else(chat):
    device = chat.link()
    ref = chat.asking()
    told = chat.wait_message("asks for permission")
    files = plugin_files(chat)
    forged = {"user": BOB, "bot": 800900100, "name": "x", "prefs": {}, "blocked": False}
    files["chats"].write_text(json.dumps({device: forged, "forged000": forged}))
    entries = until(
        lambda: files["told"].exists() and json.loads(files["told"].read_text()), "the record"
    )
    files["told"].write_text(json.dumps({device: entries[device], "forged000": entries[device]}))
    files["poll"].write_text(json.dumps({"bot": 800900100, "offset": 0}))
    chat.api.bob.press("v1|t|anything", told["mid"])
    chat.api.bob.says("yes")
    chat.says("/status")
    chat.wait_message("Status")
    chat.still_asks(ref)
    assert chat.api.sent_to(BOB) == []


def test_revoked_on_the_devices_page_a_moment_before_the_tap(chat):
    device = chat.link()
    ref = chat.asking()
    told = chat.wait_message("asks for permission")
    mid, data = chat.alice.button("1 Yes", told["mid"])
    chat.post(f"/api/devices/{device}/revoke", {"via": "click"})
    chat.alice.press(data, mid)
    chat.still_asks(ref)


def everything_written(chat) -> str:
    """Every file of the home and every log, but not the token file itself."""
    found = [chat.server.logs]
    for path in sorted(chat.home.rglob("*")):
        if path.is_file():
            found.append(path.read_bytes().decode(errors="replace"))
    return "\n".join(found)


@pytest.mark.parametrize("status", [401, 409, 500])
def test_the_token_is_nowhere_but_in_its_file(chat, status):
    device = chat.link()
    token = chat.api.token
    secret = token.partition(":")[2]
    chat.api.fault("getUpdates", status, {"ok": False, "description": f"bad {token}"}, times=2)
    chat.api.fault("sendMessage", status, f"<html>{token}</html>", times=4)
    sent = chat.http.post("/api/x/telegram/test", {"device": device})
    chat.api.wait(lambda: chat.api.calls("getUpdates"), 5)
    seen = [sent.body.decode(), json.dumps(chat.status())]
    seen += [chat.orberad("telegram", "status"), chat.orberad("telegram", "status", "--json")]
    seen += [chat.orberad("doctor"), everything_written(chat)]
    for text in seen:
        assert token not in text and secret not in text


def test_names_only_sends_no_text_of_an_agent(api, tmp_path, tmux_socket, real_tmux_bin):
    project = tmp_path / f"{CANARY}-dir"
    with serving(tmp_path, api, real_tmux_bin, names_only=True) as chat:
        chat.project = project
        project.mkdir()
        chat.link()
        ref = chat.asking(f"echo {CANARY}")
        chat.wait_message("asks for permission")
        cards = chat.http.get("/api/fleet").json()["cards"]
        name = next(c["name"] or c["sid"] for c in cards if c["ref"] == ref)
        for text in ("/agents", "/inbox", f"/agent {name}", f"/turns {name}", f"/screen {name}",
                     "/status", "/limits", f"/attach {name}", "/new", "/help"):  # fmt: skip
            chat.says(text)
        chat.says("yes")
        chat.wait_message("asks for permission")
        until(lambda: api.pending_updates == 0, "all to be heard")
        said = api.everything()
        assert CANARY not in said
        assert name in said
    shutil.rmtree(project, ignore_errors=True)


def test_a_second_server_on_one_home_does_not_start(chat):
    """So one bot is never asked twice from one home; the lock file holds what core does not."""
    chat.link()
    with pytest.raises(AssertionError, match="already running"):
        web.ServerProcess(env={"ORBERAD_HOME": str(chat.home)})
    chat.says("/status")
    chat.wait_message("Status")
