"""The pictures of the README, only when TELEGRAM_FIGURES names the folder to write them to.

The words and buttons are those of the messages a real server sent to the stand-in Bot API. The
bubbles around them are drawn here.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from agentctl_core.testing import browser, plugins, web
from playwright.sync_api import expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from realserver import ROOT, serving, until

OUT = os.environ.get("TELEGRAM_FIGURES", "")
pytestmark = [pytest.mark.e2e, pytest.mark.skipif(not OUT, reason="draws the README pictures")]

PAGE = """<!doctype html><meta charset="utf-8"><style>
body {{ margin: 0; font: 15px/1.4 system-ui, sans-serif; background: #e9edf1; color: #16191d; }}
main {{ width: 390px; padding: 16px; display: flex; flex-direction: column; gap: 8px; }}
h1 {{ font-size: 13px; font-weight: 600; color: #4a5561; margin: 0; }}
.bubble {{ background: #fff; border-radius: 12px; padding: 10px 12px; white-space: pre-wrap;
  overflow-wrap: anywhere; }}
.bubble code, .bubble pre {{ font: 13px/1.4 ui-monospace, monospace; }}
.bubble pre {{ margin: 4px 0; white-space: pre-wrap; background: #f1f3f5; padding: 6px 8px;
  border-radius: 6px; }}
.row {{ display: flex; gap: 4px; }}
.key {{ flex: 1; background: #46607a; color: #fff; border-radius: 8px; padding: 8px;
  text-align: center; font-size: 14px; }}
</style><main><h1>{title}</h1>{body}</main>"""


def draw(page, name: str, title: str, *messages: dict) -> None:
    body = ""
    for message in messages:
        body += f'<div class="bubble">{message["text"].strip()}</div>'
        for row in message["markup"]:
            keys = "".join(f'<div class="key">{b["text"]}</div>' for b in row)
            body += f'<div class="row">{keys}</div>'
    page.set_content(PAGE.format(title=title, body=body))
    page.locator("main").screenshot(path=Path(OUT) / f"{name}.png")


@pytest.fixture
def chat(api, tmp_path, tmux_socket, real_tmux_bin):
    with serving(tmp_path, api, real_tmux_bin) as made:
        yield made


def test_the_messages(chat):
    device = chat.link()
    chat.post("/api/x/telegram/prefs", {"device": device, "kinds": {"done": True}, "via": "click"})
    with browser.browser_page("chromium", browser.PHONE, "light") as page:
        ref = chat.asking("pytest -q")
        told = chat.wait_message("asks for permission")
        draw(page, "message-permission", "A permission prompt", told)
        chat.alice.taps("1 Yes", told["mid"])
        until(lambda: chat.state(ref) in ("done", "idle"), "the agent to go on")
        chat.wait_message("Answered: 1 Yes")
        answered = chat.api.chat(chat.alice.id)[told["mid"]]
        draw(page, "message-answered", "The same message after a tap", answered)
        other = chat.new_agent()
        chat.tell(other, "/ask Which file format?|YAML|TOML|JSON")
        asked = chat.wait_message("Which file format?")
        draw(page, "message-question", "A question with choices", asked)
        chat.says("/agents")
        draw(page, "message-list", "The list of agents", chat.wait_message("Agents"))
        third = chat.new_agent()
        chat.tell(third, "write the changelog")
        finished = chat.wait_message("reply: write the changelog")
        draw(page, "message-done", "An agent has finished", finished)


def test_names_only(api, tmp_path, tmux_socket, real_tmux_bin):
    with (
        serving(tmp_path, api, real_tmux_bin, names_only=True) as chat,
        browser.browser_page("chromium", browser.PHONE, "light") as page,
    ):
        chat.link()
        chat.asking("pytest -q")
        told = chat.wait_message("asks for permission")
        assert "pytest" not in told["plain"]
        draw(page, "message-names-only", "With names_only = true", told)


def test_the_pages(chat):
    with browser.browser_page("chromium", browser.DESKTOP, "light") as page:
        link = chat.post("/api/pair", {"via": "click"})["link"]
        browser.paired_page(chat.server, page, link)
        chat.link()
        page.goto(f"{chat.server.url}app/x/telegram")
        expect(page.get_by_test_id("telegram-chat")).to_be_visible()
        page.screenshot(path=Path(OUT) / "page-linked.png")
        devices = chat.http.get("/api/devices").json()["devices"]
        (mine,) = [d["id"] for d in devices if d["name"] == "test"]
        sure = {"via": "click", "confirm_self": True}
        chat.post(f"/api/devices/{mine}/revoke", sure)  # the helper of this test
        page.goto(f"{chat.server.url}app/devices")
        expect(page.get_by_text("Telegram Alice", exact=True)).to_be_visible()
        page.screenshot(path=Path(OUT) / "page-devices.png")


def test_the_page_before_setup(tmp_path):
    home = plugins.home_with(ROOT, tmp_path / "home")
    with (
        web.ServerProcess(env={"ACTL_HOME": str(home)}) as server,
        browser.browser_page("chromium", browser.PHONE, "light") as page,
    ):
        browser.paired_page(server, page)
        page.goto(f"{server.url}app/x/telegram")
        expect(page.get_by_test_id("telegram-setup")).to_be_visible()
        page.screenshot(path=Path(OUT) / "phone-setup.png", full_page=True, scale="css")
