"""On a real server: link a chat, be told of a prompt, answer it, write to the agent."""

import json

import pytest

from realserver import serving, until

pytestmark = pytest.mark.integration


@pytest.fixture
def chat(api, tmp_path, tmux_socket, real_tmux_bin):
    with serving(tmp_path, api, real_tmux_bin) as made:
        yield made


def test_a_permission_is_told_and_a_tap_answers_it(chat):
    chat.link()
    ref = chat.asking()
    told = chat.wait_message("asks for permission")
    assert "pytest -q" in told["plain"]
    assert chat.alice.buttons(told["mid"])[:1] == ["1 Yes"]
    chat.says("yes")
    chat.says("1", reply_to=told["mid"])
    chat.still_asks(ref)
    mid, _ = chat.alice.button("1 Yes")
    chat.alice.taps("1 Yes", mid)
    until(lambda: chat.state(ref) in ("done", "idle"), "the agent to go on")
    chat.wait_message("Answered: 1 Yes")


def test_commands_and_writing_to_an_agent(chat):
    chat.link()
    ref = chat.new_agent()
    name = next(c for c in chat.http.get("/api/fleet").json()["cards"] if c["ref"] == ref)
    name = name["name"] or name["sid"]
    chat.says("/agents")
    chat.wait_message(name)
    chat.says(f"@{name} /slow 1")
    chat.wait_message("Sent to")
    until(lambda: chat.state(ref) in ("done", "idle"), "the turn")
    chat.says(f"/turns {name}")
    chat.wait_message("last turns")
    chat.says(f"/screen {name}")
    chat.wait_message("Screen of")


def test_the_server_offers_its_commands_to_the_bot(chat):
    chat.running()
    assert "inbox" in {c["command"] for c in chat.api.commands}


def test_a_restart_leaves_old_buttons_dead_and_asks_again(
    api, tmp_path, tmux_socket, real_tmux_bin
):
    from agentctl_core.testing import web

    with serving(tmp_path, api, real_tmux_bin) as chat:
        chat.link()
        ref = chat.asking()
        told = chat.wait_message("asks for permission")
        mid, data = chat.alice.button("1 Yes", told["mid"])
        chat.server.stop()
        chat.alice.press(data, mid)  # while nobody listens
        with web.ServerProcess(env={"ACTL_HOME": str(chat.home)}):
            api.wait(lambda: not api.chat(chat.alice.id)[mid]["markup"], 30)
            chat.still_asks(ref)
            chat.wait_message("asks for permission")


def test_the_web_routes_and_who_may_call_them(chat):
    device = chat.link()
    viewer_link = chat.post("/api/pair", {"via": "click", "viewer": True})["link"]
    from agentctl_core.testing import web

    viewer = web.pair(chat.server.url, viewer_link)
    assert viewer.get("/api/x/telegram/status").status == 403
    for path in ("prefs", "test", "unlink"):
        assert (
            viewer.post(f"/api/x/telegram/{path}", {"device": device, "via": "click"}).status == 403
        )
    assert viewer.post("/api/channels/telegram.chat/code", {"via": "click"}).status == 403
    stranger = web.HttpSession(chat.server.url.rstrip("/"))
    assert stranger.get("/api/x/telegram/status").status in (401, 403)
    cross = chat.http.post(
        "/api/x/telegram/unlink",
        {"device": device, "via": "click"},
        headers={"Origin": "https://elsewhere.example.com", "Sec-Fetch-Site": "cross-site"},
    )
    assert cross.status == 403 and chat.status()["chats"]
    for path, body in (("prefs", {"muted_until": None}), ("test", {})):
        assert chat.http.post(f"/api/x/telegram/{path}", {"device": device, **body}).status == 403
    agent_like = chat.http.post("/api/x/telegram/unlink", {"device": device})  # no click
    assert agent_like.status == 403 and chat.status()["chats"]
    assert chat.post("/api/x/telegram/test", {"device": device, "via": "click"})["sent"] is True
    chat.wait_message("A test message")
    assert chat.post("/api/x/telegram/unlink", {"device": device, "via": "click"}) == {"ok": True}
    assert chat.status()["chats"] == []


def test_no_direct_request_links_or_unlinks_without_a_fresh_proof(chat):
    from agentctl_core.auth.stepup import StepUp

    device = chat.link()
    own = chat.http.get("/api/session").json()["device"]["id"]
    StepUp(chat.paths).forget(own)  # the proof of the pairing has lapsed
    code, unlink = "/api/channels/telegram.chat/code", "/api/x/telegram/unlink"
    claims = {"via": "click", "step_up": True, "proof": "x", "until": 9e12, "from_notice": True}
    for path, body in ((code, {}), (unlink, {"device": device})):
        for extra in ({"via": "click"}, claims):
            reply = chat.http.post(path, {**body, **extra})
            assert (reply.status, reply.json()["code"]) == (403, "step_up"), path
    # wrong proofs are none
    for proof in ({"method": "code", "code": "AAAA-AAAA"}, {"method": "tailscale"}, {}):
        assert chat.http.post("/api/login/step-up", proof).status in (400, 403)
    assert chat.http.post(unlink, {"device": device, "via": "click"}).status == 403
    assert [c["device"] for c in chat.status()["chats"]] == [device]
    right, _ = StepUp(chat.paths).new_code()
    chat.post("/api/login/step-up", {"method": "code", "code": right})
    assert chat.post(unlink, {"device": device, "via": "click"}) == {"ok": True}


@pytest.mark.parametrize(
    "key", ["enabled", "token_file", "api_base", "names_only", "web_url", "browser"]
)
def test_the_web_cannot_change_where_the_bot_reads_and_writes(chat, key):
    values = {"enabled": False, "names_only": True}
    value = values.get(key, "https://elsewhere.example.com")
    before = json.dumps(chat.status(), sort_keys=True)
    reply = chat.http.post("/api/settings", {"owner": "telegram", "values": {key: value}})
    assert reply.status in (400, 403), reply.body
    assert key in reply.body.decode()
    assert json.dumps(chat.status(), sort_keys=True) == before
    allowed = chat.http.post("/api/settings", {"owner": "telegram", "values": {"delay_s": 5}})
    assert allowed.status == 200, allowed.body
