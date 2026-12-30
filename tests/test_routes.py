"""The page's routes: what they say and change. Who may call them is tried on a real server."""

from types import SimpleNamespace

import pytest

from harness import AppWorld
from orberad_telegram import routes


@pytest.fixture
def w(api, tmp_path):
    return AppWorld(api, tmp_path)


def request(body=None, answer_from=("telegram.chat",)):
    config = {"agents.answer_from": list(answer_from)}
    return SimpleNamespace(json=body, app=SimpleNamespace(config=config))


def test_status_says_state_chats_and_answers(w):
    w.app.status.persist = True
    w.app.status.set("polling", bot="orberad_demo_bot")
    found = routes.status(w.app, request())
    assert found["state"] == "polling" and found["bot"] == "orberad_demo_bot"
    assert found["answers"] == {"allowed": True, "why": ""}
    (chat,) = found["chats"]
    assert chat["device"] == w.device and chat["answers"] is True
    assert set(chat["prefs"]) == {"kinds", "quiet", "muted_until"}
    assert w.api.token not in str(found)


def test_status_says_why_nothing_is_answered(w):
    found = routes.status(w.app, request(answer_from=()))
    assert not found["answers"]["allowed"] and "answer_from" in found["answers"]["why"]


def test_status_of_a_plugin_that_is_off(api, tmp_path):
    w = AppWorld(api, tmp_path, enabled=False)
    assert routes.status(w.app, request())["state"] == "off"


def test_prefs_are_changed_and_checked(w):
    body = {"device": w.device, "kinds": {"done": False}, "quiet": ["22:00", "07:00"]}
    found = routes.prefs(w.app, request(body))
    assert found["prefs"]["quiet"] == ["22:00", "07:00"] and not found["prefs"]["kinds"]["done"]
    assert (
        routes.prefs(w.app, request({"device": w.device, "quiet": None}))["prefs"]["quiet"] is None
    )


@pytest.mark.parametrize(
    "change",
    [
        {"kinds": {"gossip": True}},
        {"kinds": {"done": "yes"}},
        {"kinds": []},
        {"quiet": ["25:00", "26:00"]},
        {"quiet": "22-07"},
        {"muted_until": "tomorrow"},
    ],
)
def test_a_wrong_preference_is_refused(w, change):
    before = w.app.links.prefs(w.device)
    found = routes.prefs(w.app, request({"device": w.device, **change}))
    assert found.status == 400 and w.app.links.prefs(w.device) == before


@pytest.mark.parametrize("handler", [routes.prefs, routes.test, routes.unlink])
@pytest.mark.parametrize("body", [{}, {"device": "d99"}, {"device": 7}, None, []])
def test_only_a_linked_chat_is_acted_on(w, handler, body):
    assert handler(w.app, request(body)).status == 404
    assert w.count() == 0 and w.app.links.all()


def test_the_test_message_is_a_fixed_text(w):
    found = routes.test(w.app, request({"device": w.device, "text": "canaryword"}))
    assert found == {"sent": True, "text": "Sent."}
    assert w.last() == routes.TEST_TEXT and "canaryword" not in w.api.everything()


def test_unlink_ends_the_link(w):
    assert routes.unlink(w.app, request({"device": w.device})) == {"ok": True}
    assert not w.app.links.all()
