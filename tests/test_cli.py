"""`orberad telegram` and the doctor check: no token shown, nothing sent."""

import argparse
import io
import json
from types import SimpleNamespace

import pytest

import orberad_telegram
from harness import AppWorld
from orberad_telegram import cli, doctor
from orberad_telegram.poll import locked


@pytest.fixture
def w(api, tmp_path, monkeypatch):
    world = AppWorld(api, tmp_path)
    monkeypatch.setattr(orberad_telegram, "_built", [world.app])
    world.channel.code = lambda: SimpleNamespace(code="KMTW7349", expires_at=1_904_000_600.0)
    return world


def run(*words, as_json=False):
    parser = argparse.ArgumentParser()
    cli.Command.configure(parser)
    args = parser.parse_args(words)
    args.json = as_json
    out = io.StringIO()
    return cli.Command().run(args, out), out.getvalue()


def test_status_lists_the_chats(w):
    w.app.status.persist = True
    w.app.status.set("polling", bot="orberad_demo_bot")
    with locked(w.app.lock):  # as the web server that runs the bot does
        code, out = run("status")
        assert code == 0 and "polling" in out and w.device in out and "can answer prompts" in out
        found = json.loads(run("status", as_json=True)[1])
        assert found["chats"][0]["device"] == w.device
        assert run()[1] == out


def test_status_does_not_say_running_for_a_server_that_is_gone(w):
    w.app.status.persist = True
    w.app.status.set("polling")
    assert "stopped: The web server is not running." in run("status")[1]


def test_pair_prints_a_code_and_says_it_cannot_answer(w):
    w.app.status.persist = True
    w.app.status.set("polling", bot="orberad_demo_bot")
    code, out = run("pair")
    assert code == 0 and "/pair KMTW7349" in out and "@orberad_demo_bot" in out
    assert "not answer prompts" in out


def test_unpair_one_chat(w):
    code, out = run("unpair")
    assert code == 0 and "Unlinked" in out and not w.app.links.all()


def test_unpair_of_several_asks_which(api, tmp_path, monkeypatch):
    w = AppWorld(api, tmp_path, link=("alice", "bob"))
    monkeypatch.setattr(orberad_telegram, "_built", [w.app])
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    code, out = run("unpair")
    assert code == 1 and "Name one" in out and len(w.app.links.all()) == 2
    code, out = run("unpair", w.link["bob"].device)
    assert code == 0 and [ln.device for ln in w.app.links.all()] == [w.device]


def test_nothing_shows_the_token_or_sends(w):
    for words in (("status",), ("pair",), ("unpair",)):
        _, out = run(*words)
        assert w.api.token not in out
    assert not w.api.requests


def token_file(tmp_path, mode, text):
    path = tmp_path / "token"
    path.write_text(text)
    path.chmod(mode)
    return str(path)


def test_doctor(api, tmp_path):
    assert doctor.check(None)["detail"] == "off"
    good = token_file(tmp_path, 0o600, api.token)
    w = AppWorld(api, tmp_path, token_file=good, api_base=api.url)
    assert doctor.check(w.app)["status"] == "ok"
    token_file(tmp_path, 0o644, api.token)
    found = doctor.check(w.app)
    assert found["status"] == "fail" and api.token not in str(found)
    assert not api.requests
