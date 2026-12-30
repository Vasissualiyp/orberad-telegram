"""A terminal's text as a PNG, drawn by the configured Chromium.

The page is made here from escaped text: no script, no address, and a policy that loads and runs
nothing. The browser gets a temporary profile, a name resolver that answers nothing and a proxy that
leads nowhere, and its whole process group is ended after at most fifteen seconds. The sandbox of
the browser stays on. (Scripts are not switched off by a flag: then it takes no screenshot.)
"""

from __future__ import annotations

import contextlib
import html
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path

LINES_MAX, COLS_MAX, COLS_MIN = 120, 200, 40
LINES_MIN = 10  # Chromium leaves a lower window partly or wholly unpainted
CHAR_W, LINE_H, PAD = 8.5, 18, 12
TIMEOUT_S = 15
PNG_MAX = 10 * 1024 * 1024

_FG_COLORS = {
    30: "#2e3436", 31: "#cc0000", 32: "#4e9a06", 33: "#c4a000",
    34: "#3465a4", 35: "#75507b", 36: "#06989a", 37: "#d3d7cf",
    90: "#555753", 91: "#ef2929", 92: "#8ae234", 93: "#fce94f",
    94: "#729fcf", 95: "#ad7fa8", 96: "#34e2e2", 97: "#eeeeec",
}  # fmt: skip
_BG_COLORS = {code + 10: colour for code, colour in _FG_COLORS.items()}
_RESET_CODE = re.compile(r"\x1b\[([0-9;]*)m")
_STRIP_OTHER = re.compile(r"\x1b\[[^m]*[A-LNP-Z]|\x1b\][^\x07]*\x07|\x1b[^\[\]]")
_CUBE_LEVELS = (0, 95, 135, 175, 215, 255)


class RenderUnavailable(Exception):
    """No picture: the reason is in the text."""


def _256color_to_hex(n: int) -> str:
    if n < 16:
        return _FG_COLORS[30 + n] if n < 8 else _FG_COLORS[90 + n - 8]
    if n < 232:
        n -= 16
        r, g, b = _CUBE_LEVELS[n // 36], _CUBE_LEVELS[n // 6 % 6], _CUBE_LEVELS[n % 6]
        return f"#{r:02x}{g:02x}{b:02x}"
    v = 8 + 10 * (min(n, 255) - 232)
    return f"#{v:02x}{v:02x}{v:02x}"


def _extended(codes: list, i: int) -> tuple[str, int]:
    """The colour of a 38;5;N or 38;2;R;G;B sequence, and how many codes it took."""
    if codes[i + 1 : i + 2] == [5] and len(codes) > i + 2:
        return _256color_to_hex(codes[i + 2]), 3
    if codes[i + 1 : i + 2] == [2] and len(codes) > i + 4:
        r, g, b = (min(c, 255) for c in codes[i + 2 : i + 5])
        return f"#{r:02x}{g:02x}{b:02x}", 5
    return "", 1


def _parse_sgr_codes(codes: list, style: dict) -> None:
    """Apply the numbers of one SGR sequence to {"fg", "bg", "bold"}."""
    i = 0
    while i < len(codes):
        code, took = codes[i], 1
        if code == 0:
            style.update(fg="", bg="", bold=False)
        elif code == 1:
            style["bold"] = True
        elif code == 22:
            style["bold"] = False
        elif code in _FG_COLORS:
            style["fg"] = _FG_COLORS[code]
        elif code == 39:
            style["fg"] = ""
        elif code in _BG_COLORS:
            style["bg"] = _BG_COLORS[code]
        elif code == 49:
            style["bg"] = ""
        elif code in (38, 48):
            colour, took = _extended(codes, i)
            style["fg" if code == 38 else "bg"] = colour
        i += took


def _span(text: str, style: dict) -> str:
    text = html.escape(_STRIP_OTHER.sub("", text).replace("\x1b", ""))
    css = []
    if style["fg"]:
        css.append(f"color:{style['fg']}")
    if style["bg"]:
        css.append(f"background:{style['bg']}")
    if style["bold"]:
        css.append("font-weight:bold")
    return f'<span style="{";".join(css)}">{text}</span>' if css and text else text


def ansi_to_html(text: str, title: str) -> str:
    style = {"fg": "", "bg": "", "bold": False}
    out = []
    for number, piece in enumerate(_RESET_CODE.split(text)):
        if number % 2:
            codes = [int(c) if c.isdecimal() else 0 for c in piece.split(";")[:32] if len(c) < 4]
            _parse_sgr_codes(codes or [0], style)
        else:
            out.append(_span(piece, style))
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" '
        "content=\"default-src 'none'; style-src 'unsafe-inline'\">"
        f"<style>body{{margin:0;padding:{PAD}px;background:#1e1e1e;color:#d4d4d4}}"
        f"pre{{margin:0;font:13px monospace;line-height:{LINE_H}px}}"
        "h1{margin:0 0 6px;font:bold 13px monospace;color:#9cdcfe}</style></head>"
        f"<body><h1>{html.escape(title)}</h1><pre>{''.join(out)}</pre></body></html>"
    )


def size_of(text: str) -> tuple[int, int]:
    lines = _RESET_CODE.sub("", _STRIP_OTHER.sub("", text)).split("\n")
    cols = max(COLS_MIN, min(COLS_MAX, max((len(line) for line in lines), default=0)))
    rows = max(LINES_MIN, min(LINES_MAX, len(lines)))
    return int(cols * CHAR_W) + 2 * PAD, (rows + 2) * LINE_H + 2 * PAD


def clip(text: str) -> str:
    """At most 120 lines of 200 characters of text, with room for two colours at each of them."""
    lines = []
    for line in text.split("\n")[-LINES_MAX:]:
        kept, seen = [], 0
        for number, piece in enumerate(re.split(r"(\x1b\[[0-9;]*m)", line)):
            if number % 2 == 0:
                kept.append(piece[: max(0, COLS_MAX - seen)])
                seen += len(piece)
            elif len(kept) < COLS_MAX * 8:
                kept.append(piece)
        lines.append("".join(kept))
    return "\n".join(lines)


def _argv(browser: str, work: Path, width: int, height: int) -> list[str]:
    return [
        browser,
        "--headless",
        "--disable-gpu",
        "--hide-scrollbars",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-sync",
        "--disable-component-update",
        "--host-resolver-rules=MAP * ~NOTFOUND",
        "--proxy-server=127.0.0.1:9",
        f"--user-data-dir={work / 'profile'}",
        f"--window-size={width},{height}",
        "--force-device-scale-factor=2",
        f"--screenshot={work / 'screen.png'}",
        (work / "screen.html").as_uri(),
    ]


def _environment(work: Path) -> dict[str, str]:
    """Nothing of the person's session but what fonts and the program itself need."""
    keep = ("PATH", "LANG", "LC_ALL", "FONTCONFIG_FILE", "FONTCONFIG_PATH", "TZ")
    env = {name: os.environ[name] for name in keep if name in os.environ}
    return env | {
        "HOME": str(work),
        "XDG_CONFIG_HOME": str(work / "config"),
        "XDG_CACHE_HOME": str(work / "cache"),
        "TMPDIR": str(work),
    }


def render(browser: str, text: str, title: str, *, timeout: float = TIMEOUT_S) -> bytes:
    """PNG bytes of `text` (with SGR colours). RenderUnavailable otherwise."""
    text = clip(text)
    width, height = size_of(text)
    with tempfile.TemporaryDirectory(
        prefix="orberad-telegram-", ignore_cleanup_errors=True
    ) as name:
        work = Path(name)  # mode 0700
        (work / "screen.html").write_text(ansi_to_html(text, title), encoding="utf-8")
        try:
            process = subprocess.Popen(  # noqa: S603 - the program is the one config.toml names
                _argv(browser, work, width, height),
                cwd=work,
                env=_environment(work),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except (OSError, ValueError) as error:
            raise RenderUnavailable(f"the browser did not start: {type(error).__name__}") from None
        try:
            status = process.wait(timeout)
        except subprocess.TimeoutExpired:
            raise RenderUnavailable("the browser took too long") from None
        finally:
            _end(process)
        try:
            with open(work / "screen.png", "rb") as file:
                data = file.read(PNG_MAX + 1)
        except OSError:
            raise RenderUnavailable(f"the browser drew nothing (status {status})") from None
    if not data.startswith(b"\x89PNG") or len(data) > PNG_MAX:
        raise RenderUnavailable("the browser drew nothing usable")
    return data


def _end(process: subprocess.Popen) -> None:
    """The browser and whatever it started."""
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()
