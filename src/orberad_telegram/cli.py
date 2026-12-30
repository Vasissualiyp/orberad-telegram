"""`orberad telegram`: what the bot does, and linking and unlinking chats. It never shows the token
and cannot send a message. An agent may not run it."""

from __future__ import annotations

import argparse
import sys
from typing import TextIO

from orberad.cli import output
from orberad.kernel.clock import iso
from orberad.kernel.errors import OrberadError

import orberad_telegram
from orberad_telegram.app import App
from orberad_telegram.poll import held
from orberad_telegram.status import TEXTS

READ_ONLY = (
    "This link can read and write, but not answer prompts. For one that can, use the Telegram page."
)


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        commands = parser.add_subparsers(dest="sub", metavar="SUBCOMMAND")
        commands.add_parser("status", help="what the bot does and which chats are linked")
        commands.add_parser("pair", help="a code that links a chat (it cannot answer prompts)")
        sub = commands.add_parser("unpair", help="unlink a chat")
        sub.add_argument("device", metavar="DEVICE", nargs="?")

    def run(self, args: argparse.Namespace, out: TextIO) -> int:
        app = orberad_telegram.running_app()
        command = {"pair": _pair, "unpair": _unpair}.get(args.sub, _status)
        try:
            return command(app, args, out)
        except OrberadError as error:
            output.error_line(sys.stderr, str(error), error.code, as_json=args.json)
            return 1


def _chats(app: App) -> list[dict]:
    devices = {d.id: d for d in app.channel().links()}
    return [
        {
            "device": link.device,
            "name": devices[link.device].name,
            "since": devices[link.device].created,
            "answers": not app.channel().may_answer(link.device),
        }
        for link in app.links.all()
    ]


def _status(app: App, args: argparse.Namespace, out: TextIO) -> int:
    found = app.status.snapshot()
    state, text = found["state"], found["text"]
    if not held(app.lock):  # what a server that is gone wrote last does not hold any more
        state, text = "stopped", TEXTS["stopped"]
    if not app.settings.enabled:
        state, text = "off", "The plugin is off: set enabled = true in [plugins.telegram]."
    data = {
        "enabled": app.settings.enabled,
        "state": state,
        "text": text,
        "bot": found["bot"],
        "names_only": app.settings.names_only,
        "chats": _chats(app),
    }
    if args.json:
        output.emit_json(out, data)
        return 0
    bot = f" (@{data['bot']})" if data["bot"] else ""
    print(f"{state}{bot}: {text}", file=out)
    if app.settings.names_only:
        print("names_only: no text of an agent is sent", file=out)
    for chat in data["chats"]:
        answers = "can answer prompts" if chat["answers"] else "cannot answer prompts"
        print(f"{chat['device']}  {chat['name']}  since {chat['since']}  {answers}", file=out)
    if not data["chats"]:
        print("No linked chat. orberad telegram pair", file=out)
    return 0


def _pair(app: App, args: argparse.Namespace, out: TextIO) -> int:
    code = app.channel().code()
    bot = app.status.snapshot()["bot"]
    if args.json:
        output.emit_json(out, {"code": code.code, "expires_at": code.expires_at, "bot": bot})
        return 0
    expires = code.expires_at
    until = expires if isinstance(expires, str) else iso(expires)
    print(f"Code: {code.code}  (until {until})", file=out)
    print(f"Send /pair {code.code} to {'@' + bot if bot else 'your bot'} in Telegram.", file=out)
    print(READ_ONLY, file=out)
    return 0


def _which(chats: list, out: TextIO) -> str:
    for number, chat in enumerate(chats, 1):
        print(f"{number}. {chat['device']}  {chat['name']}", file=out)
    if not sys.stdin.isatty():
        print("Name one: orberad telegram unpair DEVICE", file=out)
        return ""
    print("Which one (number)? ", end="", file=out, flush=True)
    answer = sys.stdin.readline().strip()
    if answer.isdecimal() and 1 <= int(answer) <= len(chats):
        return chats[int(answer) - 1]["device"]
    return ""


def _unpair(app: App, args: argparse.Namespace, out: TextIO) -> int:
    chats = _chats(app)
    device = args.device
    if not device:
        if not chats:
            print("No linked chat.", file=out)
            return 0
        device = chats[0]["device"] if len(chats) == 1 else _which(chats, out)
    link = next((ln for ln in app.links.all() if ln.device == device), None)
    if link is None:
        print("Nothing was unlinked." if not device else "No such linked chat.", file=sys.stderr)
        return 1
    app.links.unlink(link)
    app.told.forget(link.device)
    print(f"Unlinked {link.device}.", file=out)
    return 0
