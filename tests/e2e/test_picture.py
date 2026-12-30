"""A real Chromium draws a screen: scripts and the network stay off."""

import base64
import http.server
import threading

import pytest

pytest.importorskip("playwright.sync_api")

from agentctl_core.testing import browser
from playwright.sync_api import sync_playwright

from actl_telegram import picture

pytestmark = pytest.mark.e2e


@pytest.fixture(scope="module")
def chromium():
    with sync_playwright() as playwright:
        return playwright.chromium.executable_path


@pytest.fixture
def listener():
    """(its address, the paths it was asked for)."""
    asked = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(204)
            self.end_headers()

        def log_message(self, *args):
            pass

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}", asked
        server.shutdown()


LAST_LIGHT = """async (png) => {
  const image = new Image();
  image.src = 'data:image/png;base64,' + png;
  await image.decode();
  const canvas = new OffscreenCanvas(image.width, image.height).getContext('2d');
  canvas.drawImage(image, 0, 0);
  const { data } = canvas.getImageData(0, 0, image.width, image.height);
  const red = data.filter((_, i) => i % 4 === 0);
  return [image.width, image.height, Math.floor(red.findLastIndex((v) => v > 150) / image.width)];
}"""


@pytest.mark.parametrize("lines", [1, 3, 5, 40, 120])
def test_a_screen_is_drawn_to_its_last_line(chromium, lines):
    text = "\n".join(["\x1b[32mok\x1b[0m <b>16 passed</b>"] * lines)
    png = picture.render(chromium, text, "parser")
    with browser.browser_page("chromium", browser.DESKTOP, "light") as page:
        width, height, last = page.evaluate(LAST_LIGHT, base64.b64encode(png).decode())
    assert (width, height) == tuple(2 * n for n in picture.size_of(text))
    assert last > 2 * (picture.PAD + picture.LINE_H * lines)


@pytest.mark.parametrize("guard", ["policy", "flags"])
def test_each_guard_alone_keeps_the_page_off_the_network(chromium, listener, monkeypatch, guard):
    address, asked = listener
    page = picture.ansi_to_html("", "")
    if guard == "policy":
        real = picture._argv
        monkeypatch.setattr(
            picture,
            "_argv",
            lambda *args: [a for a in real(*args) if not a.startswith(("--host-", "--proxy"))],
        )
    else:
        page = "<!DOCTYPE html><html><body></body></html>"
    wants = f"<img src='{address}/img'><script>fetch('{address}/js')</script>"
    page = page.replace("</body>", f"{wants}</body>")
    monkeypatch.setattr(picture, "ansi_to_html", lambda *args: page)
    assert picture.render(chromium, "x", "x") and asked == []
