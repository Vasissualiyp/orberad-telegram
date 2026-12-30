"""Who is linked comes from core; chats.json holds preferences only."""

from fake_bot_api import ALICE, BOB, BOT_ID
from fakes import FakeChannel, Store
from orberad_telegram.links import Link, Links, clean_prefs, silent


def make(bot=BOT_ID):
    channel, store = FakeChannel(), Store()
    return channel, store, Links(lambda: channel, store, lambda: bot)


def test_of_finds_the_person_and_marks_them_seen():
    channel, _, links = make()
    device = channel.add(ALICE)
    assert links.of(ALICE) == Link(device, ALICE, BOT_ID)
    assert channel.seen_calls == [device]
    assert links.of(BOB) is None


def test_a_link_of_another_bot_is_no_link():
    channel, _, links = make()
    channel.add(ALICE, bot=1)
    assert links.all() == [] and links.of(ALICE) is None


def test_target_asks_core_every_time():
    channel, _, links = make()
    device = channel.add(ALICE)
    link = links.of(ALICE)
    assert links.target(link) == ALICE
    assert links.target(Link(device, BOB, BOT_ID)) is None  # another chat under this device
    channel.unlink(device)
    assert links.target(link) is None


def test_nothing_without_a_bot():
    channel, _, links = make(bot=0)
    channel.codes["C"] = True
    assert links.all() == [] and links.redeem("C", ALICE, "Alice") is None
    assert channel.codes


def test_redeem_links_and_ends_the_older_link_of_the_same_person():
    channel, store, links = make()
    old = channel.add(ALICE, answers=False)
    other = channel.add(BOB)
    channel.codes["GOOD"] = True
    link = links.redeem("GOOD", ALICE, "Al\u202eice " + "x" * 80)
    assert link.device != old and set(channel.devices) == {other, link.device}
    name = channel.devices[link.device].name
    assert name.startswith("Telegram Alice") and len(name) <= 40 and "\u202e" not in name
    assert link.device in store.data
    assert links.redeem("BAD", ALICE, "Alice") is None


def test_unlink_forgets_and_twice_is_fine():
    channel, store, links = make()
    link = Link(channel.add(ALICE), ALICE, BOT_ID)
    links.set_blocked(link.device, True)
    links.unlink(link)
    links.unlink(link)
    assert store.data == {} and channel.devices == {}


def test_editing_the_file_links_nobody():
    channel, store, links = make()
    device = channel.add(ALICE)
    store.data = {device: {"user": BOB, "bot": BOT_ID}, "forged": {"user": BOB, "bot": BOT_ID}}
    assert links.of(BOB) is None and [link.user for link in links.all()] == [ALICE]


def test_preferences_are_cleaned_and_merged():
    _, store, links = make()
    assert links.prefs("d1") == {
        "kinds": {
            "permission": True,
            "question": True,
            "error": True,
            "done": True,
            "limited": False,
        },
        "quiet": None,
        "muted_until": None,
    }
    links.set_prefs("d1", kinds={"done": False}, quiet=["22:00", "07:00"])
    prefs = links.set_prefs("d1", kinds={"limited": True, "gibberish": True})
    assert prefs["kinds"]["done"] is False and prefs["kinds"]["limited"] is True
    assert prefs["quiet"] == ["22:00", "07:00"] and "gibberish" not in prefs["kinds"]
    store.data = {"d1": {"prefs": "x"}}
    assert links.prefs("d1")["quiet"] is None


def test_quiet_values_that_make_no_sense_are_dropped():
    for quiet in (["22:00"], ["25:00", "01:00"], ["1:00", "02:00"], ["05:00", "05:00"], "x"):
        assert clean_prefs({"quiet": quiet})["quiet"] is None
    for until in ("soon", "2030-01-01T00:00:00", 5):
        assert clean_prefs({"muted_until": until})["muted_until"] is None


def test_silent_in_muted_and_quiet_time(monkeypatch):
    import time

    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        noon = 1_893_499_200.0  # 2030-01-01T12:00:00Z
        muted = {"muted_until": "2030-01-01T12:30:00+00:00", "quiet": None}
        assert silent(muted, noon) and not silent(muted, noon + 3600)
        night = {"muted_until": None, "quiet": ["22:00", "07:00"]}
        assert not silent(night, noon)
        assert silent(night, noon + 11 * 3600) and silent(night, noon - 6 * 3600)
        day = {"muted_until": None, "quiet": ["11:00", "13:00"]}
        assert silent(day, noon) and not silent(day, noon + 3600)
    finally:
        monkeypatch.undo()
        time.tzset()
