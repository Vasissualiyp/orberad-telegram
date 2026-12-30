"""/screen: text, or a picture drawn by the configured browser (here a stand-in program)."""

import contextlib
import sys

import pytest

from harness import AppWorld
from orberad_telegram import picture, say, shot

PNG = b"\x89PNG\r\n\x1a\nstand-in"
BROWSER = """#!{python}
import pathlib, sys, time
args = dict(a.split("=", 1) for a in sys.argv[1:] if "=" in a)
pathlib.Path({seen!r}).write_text("\\n".join(sys.argv[1:]) + "\\n" +
    pathlib.Path(sys.argv[-1][7:]).read_text())
time.sleep({sleep})
pathlib.Path(args["--screenshot"]).write_bytes({png!r})
"""


def browser(tmp_path, sleep=0, png=PNG):
    script, seen = tmp_path / "browser", tmp_path / "seen.txt"
    script.write_text(BROWSER.format(python=sys.executable, seen=str(seen), sleep=sleep, png=png))
    script.chmod(0o755)
    return str(script), seen


def world(api, tmp_path, **conf):
    w = AppWorld(api, tmp_path, **conf)
    w.agent("linter", "done", unseen=True)
    token = "ghp_" + "a1B2" * 9
    w.backend.screens["box1/linter"] = f"\x1b[31mred\x1b[0m <tags>\nkey {token}\n\u202elast"
    return w


def seen_acts(w):
    return [a for a in w.backend.acts if a[1] == "seen"]


def test_without_a_browser_the_screen_is_text(api, tmp_path):
    w = world(api, tmp_path)
    w.says("/screen linter")
    assert "red <tags>" in w.last() and "last" in w.last() and "\x1b" not in w.last()
    assert "ghp_a1B2" not in w.api.everything() and "\u202e" not in w.api.everything()
    assert len(seen_acts(w)) == 1


def test_with_a_browser_it_is_a_picture_of_a_page_that_loads_nothing(api, tmp_path):
    program, seen = browser(tmp_path)
    w = world(api, tmp_path, browser=program)
    w.says("/screen linter")
    assert w.alice.last()["photo"] and "Screen of linter" in w.last()
    page = seen.read_text()
    assert "default-src 'none'" in page and "&lt;tags&gt;" in page and "ghp_a1B2" not in page
    for flag in ("--headless", "MAP * ~NOTFOUND", "--proxy-server="):
        assert flag in page
    assert "--no-sandbox" not in page


def test_a_browser_that_fails_gives_text(api, tmp_path):
    w = world(api, tmp_path, browser=str(tmp_path / "no-such-program"))
    w.says("/screen linter")
    assert "no picture" in w.last() and "red <tags>" in w.last()


def test_a_browser_that_takes_too_long_is_ended(tmp_path):
    program, _ = browser(tmp_path, sleep=30)
    with pytest.raises(picture.RenderUnavailable, match="too long"):
        picture.render(program, "x", "t", timeout=0.5)


def test_what_is_no_picture_is_not_sent(tmp_path):
    program, _ = browser(tmp_path, png=b"<html>")
    with pytest.raises(picture.RenderUnavailable, match="nothing usable"):
        picture.render(program, "x", "t")


def test_one_screen_of_an_agent_in_ten_seconds_and_thirty_an_hour(api, tmp_path):
    w = world(api, tmp_path)
    w.says("/screen linter")
    w.says("/screen linter")
    assert "10 seconds" in w.last() and len(seen_acts(w)) == 1
    for n in range(29):
        assert shot.check_rate(w.app, w.device, f"box1/job{n}") == ""
        w.clock.tick(11)
    w.clock.tick(11)
    assert "30 screens" in shot.check_rate(w.app, w.device, "box1/last")


def test_lines_of_the_screen(api, tmp_path):
    w = world(api, tmp_path)
    w.says("/screen linter 1")
    assert "last" in w.last() and "red" not in w.last()


def test_the_picture_has_at_most_120_lines_of_200():
    text = picture.clip("\n".join(["x" * 500] * 300))
    lines = text.split("\n")
    assert len(lines) == 120 and max(map(len, lines)) == 200


def test_a_line_of_many_colours_keeps_its_text_up_to_column_200():
    colour = "\x1b[38;2;200;200;200m\x1b[48;2;100;100;100m"
    line = "".join(f"{colour}{'x' if n < 200 else 'y'}" for n in range(300)) + f"{colour}yyyyy"
    assert picture._RESET_CODE.sub("", picture.clip(line)) == "x" * 200


def test_colour_does_not_hide_a_secret():
    token = "ghp_" + "a1B2" * 9
    coloured = f"{token[:10]}\x1b[1m{token[10:]}\x1b[0m"
    assert token not in picture._STRIP_OTHER.sub("", shot.redacted(coloured)).replace("\x1b[1m", "")


def test_names_only_reads_no_screen(api, tmp_path):
    w = world(api, tmp_path, names_only=True)
    w.says("/screen linter")
    assert "names_only" in w.last() and "red" not in w.api.everything()


def test_names_only_draws_no_screen_from_a_button_either(api, tmp_path):
    w = world(api, tmp_path, names_only=True)
    card = w.backend.cards["box1/linter"]
    assert shot.show(w.app, w.link["alice"], card) == say.NAMES_ONLY
    assert "red" not in w.api.everything()


def test_the_button_says_when_it_is_too_soon(api, tmp_path):
    w = world(api, tmp_path)
    w.says("/agent linter")
    mid = w.alice.last()["mid"]
    w.taps("Screen", mid)
    w.taps("Screen", mid)
    assert "10 seconds" in w.last()


@pytest.mark.parametrize("sleep", [0, 30])
def test_nothing_of_a_picture_stays_on_the_disk(tmp_path, monkeypatch, sleep):
    program, _ = browser(tmp_path, sleep=sleep)
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(picture.tempfile, "tempdir", str(work))
    with contextlib.suppress(picture.RenderUnavailable):
        picture.render(program, "x", "t", timeout=1 if sleep else 15)
    assert list(work.iterdir()) == []
