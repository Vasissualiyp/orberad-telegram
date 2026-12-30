"""The plugin's page in a real browser over a real server, at desktop and phone width, light and
dark: not set up, a code shown, a linked chat, and a bot that is used elsewhere."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

pytest.importorskip("playwright.sync_api")

from agentctl_core.auth.stepup import StepUp
from agentctl_core.testing import browser, plugins, web
from playwright.sync_api import expect

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from realserver import ROOT, serving, until

pytestmark = pytest.mark.e2e

SIZES = {"desktop": browser.DESKTOP, "phone": browser.PHONE}
SHOTS = Path(os.environ.get("TELEGRAM_SHOTS") or ROOT / "tests" / "e2e" / "out")
SMALL = """() => [...document.querySelectorAll('.tg-page button, .tg-page a.btn, .tg-check')]
  .filter(e => e.offsetParent && e.getBoundingClientRect().height < 32)
  .map(e => e.textContent)"""
CUT = """() => [...document.querySelectorAll('.tg-page *')]
  .filter(e => e.offsetParent && e.scrollWidth > e.clientWidth + 1
    && getComputedStyle(e).overflow !== 'visible')
  .map(e => e.className)"""


def virtual_authenticator(page) -> None:
    """A platform authenticator that always agrees and has verified its user."""
    session = page.context.new_cdp_session(page)
    session.send("WebAuthn.enable")
    options = {
        "protocol": "ctap2",
        "transport": "internal",
        "hasResidentKey": True,
        "hasUserVerification": True,
        "isUserVerified": True,
        "automaticPresenceSimulation": True,
    }
    session.send("WebAuthn.addVirtualAuthenticator", {"options": options})


def look(page, name: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=SHOTS / f"{name}.png", full_page=True)
    wide = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
    assert wide <= 0, f"{name}: sideways scroll of {wide}"
    assert page.evaluate(SMALL) == [], name
    assert page.evaluate(CUT) == [], name


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_not_set_up(tmp_path, size, theme):
    home = plugins.home_with(ROOT, tmp_path / "home")
    with (
        web.ServerProcess(env={"ACTL_HOME": str(home)}) as server,
        browser.browser_page("chromium", SIZES[size], theme) as page,
    ):
        watch = browser.watch_console(page)
        browser.paired_page(server, page)
        page.goto(f"{server.url}app/x/telegram")
        expect(page.get_by_test_id("telegram-state")).to_contain_text("Off")
        expect(page.get_by_test_id("telegram-setup")).to_contain_text("@BotFather")
        expect(page.get_by_test_id("telegram-leaves")).to_contain_text("not end-to-end encrypted")
        expect(page.get_by_role("button", name="Link a chat")).to_be_hidden()
        look(page, f"off-{size}-{theme}")
        browser.assert_clean(watch)


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_link_a_chat_and_set_it(api, tmp_path, tmux_socket, real_tmux_bin, size, theme):
    with (
        serving(tmp_path, api, real_tmux_bin) as chat,
        browser.browser_page("chromium", SIZES[size], theme) as page,
    ):
        watch = browser.watch_console(page)
        chat.running()
        link = chat.post("/api/pair", {"via": "click"})["link"]
        browser.paired_page(chat.server, page, link)
        page.goto(f"{chat.server.url}app/x/telegram")
        expect(page.get_by_test_id("telegram-state")).to_contain_text("Running")
        rights = page.get_by_test_id("telegram-rights")
        expect(rights).to_contain_text("gives it rights over your agents")  # before a code is made
        look(page, f"link-{size}-{theme}")
        page.get_by_role("button", name="Link a chat").click()
        code = page.get_by_test_id("telegram-code")
        expect(code).to_contain_text("/pair ")
        expect(page.get_by_role("link", name="Open the bot in Telegram")).to_have_attribute(
            "href", f"https://t.me/actl_demo_bot?start={code.inner_text().split()[1]}"
        )
        expect(rights).to_be_visible()  # and beside the code
        look(page, f"code-{size}-{theme}")
        chat.says(code.inner_text())
        card = page.get_by_test_id("telegram-chat")
        expect(card).to_contain_text("Can answer prompts.")
        page.get_by_role("button", name="Done").click()
        card.get_by_label("Finished").uncheck()
        card.get_by_label("Quiet from").fill("22:00")
        card.get_by_label("Quiet to").fill("07:00")
        chat.says("/menu")  # the chat was used: the card is drawn again, the times stay
        page.wait_for_timeout(6000)
        expect(card.get_by_label("Quiet from")).to_have_value("22:00")
        card.get_by_role("button", name="Save").click()
        expect(card.get_by_role("button", name="Off")).to_be_visible()
        expect(card.get_by_role("button", name="Unmute")).to_have_count(0)
        card.get_by_role("button", name="Mute 2 h").click()
        expect(card).to_contain_text("Muted until")
        expect(card.get_by_role("button", name="Unmute")).to_be_visible()
        expect(card.get_by_role("button", name="Mute 2 h")).to_be_focused()
        expect(page.get_by_test_id("telegram-names")).to_contain_text("is off")
        expect(page.get_by_test_id("telegram-state")).not_to_contain_text("Running.")
        expect(card.get_by_label("Finished")).not_to_be_checked()
        card.get_by_role("button", name="Send a test").click()
        chat.wait_message("A test message")
        look(page, f"chat-{size}-{theme}")
        page.goto(f"{chat.server.url}app/devices")
        expect(page.get_by_text("Telegram Alice", exact=True)).to_be_visible()
        page.screenshot(path=SHOTS / f"devices-{size}-{theme}.png", full_page=True)
        page.goto(f"{chat.server.url}app/x/telegram")
        card.get_by_role("button", name="Unlink").click()
        page.get_by_role("dialog").get_by_role("button", name="Unlink").click()
        expect(card).to_have_count(0)
        browser.assert_clean(watch)


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("size", ["desktop", "phone"])
def test_the_bot_is_used_elsewhere(api, tmp_path, tmux_socket, real_tmux_bin, size, theme):
    conflict = {"ok": False, "description": "Conflict: terminated by other getUpdates request"}
    api.fault("getUpdates", 409, conflict, times=1000)
    with (
        serving(tmp_path, api, real_tmux_bin) as chat,
        browser.browser_page("chromium", SIZES[size], theme) as page,
    ):
        until(lambda: chat.status()["state"] == "conflict", "the conflict")
        link = chat.post("/api/pair", {"via": "click"})["link"]
        browser.paired_page(chat.server, page, link)
        page.goto(f"{chat.server.url}app/x/telegram")
        expect(page.get_by_test_id("telegram-state")).to_contain_text("nother program uses")
        look(page, f"conflict-{size}-{theme}")


def test_a_passkey_confirms_that_it_is_you(api, tmp_path, tmux_socket, real_tmux_bin):
    with (
        serving(tmp_path, api, real_tmux_bin) as chat,
        browser.browser_page("chromium", browser.DESKTOP, "light") as page,
    ):
        watch = browser.watch_console(page)
        watch.allow(r"403")  # "confirm it is you"
        chat.running()
        # passkeys are for a name, so the server is opened as localhost
        url = chat.server.url.replace("//127.0.0.1:", "//localhost:")
        link = chat.post("/api/pair", {"via": "click"})["link"]
        browser.paired_page(chat.server, page, link.replace("//127.0.0.1:", "//localhost:"))
        virtual_authenticator(page)
        page.goto(f"{url}app/devices")
        page.get_by_role("button", name="Add a passkey").click()
        page.locator("#passkey-label").fill("Laptop")
        page.get_by_role("button", name="Continue").click()
        expect(page.locator("#passkeys .row")).to_contain_text("Works here")

        own = page.evaluate("async () => (await (await fetch('/api/session')).json()).device.id")
        StepUp(chat.paths).forget(own)  # the fresh proof of the pairing has lapsed
        page.goto(f"{url}app/x/telegram")
        button = page.get_by_role("button", name="Link a chat")
        asked = page.get_by_role("dialog").filter(has_text="Confirm it is you")
        button.click()
        asked.get_by_role("button", name="Cancel").click()
        expect(asked).to_have_count(0)
        expect(button).to_be_focused()
        expect(page.locator(".tg-warn:visible")).to_have_count(0)

        button.click()
        asked.get_by_role("button", name="Use a passkey").click()
        code = page.get_by_test_id("telegram-code")
        expect(code).to_contain_text("/pair ")
        expect(asked).to_have_count(0)

        # an unlink signs a device out: core's own page wants a proof for that, and so does this one
        chat.says(code.inner_text())
        card = page.get_by_test_id("telegram-chat")
        expect(card).to_be_visible()
        StepUp(chat.paths).forget(own)
        for way in ("Cancel", "Use a passkey"):
            card.get_by_role("button", name="Unlink").click()
            page.get_by_role("dialog").get_by_role("button", name="Unlink").click()
            asked.get_by_role("button", name=way).click()
            expect(asked).to_have_count(0)
            expect(card).to_have_count(1 if way == "Cancel" else 0)
            expect(page.locator(".toast", has_text="confirm it is you")).to_have_count(0)
        browser.assert_clean(watch)
