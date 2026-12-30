"""A stand-in for the Telegram Bot API, on 127.0.0.1 only. Tests use it; it also runs by hand:

    python tests/fake_bot_api.py --port 8099 --token-file /tmp/demo/token

It keeps every request, checks the limits the real service checks, and lets a test be a person in
a private chat: `person.says(...)`, `person.taps(...)`. `fault(...)` makes one method fail.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import html
import json
import os
import secrets
import string
import threading
import time
from email.parser import BytesParser
from email.policy import default as email_policy
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

BOT_ID = 800900100
BOT_NAME = "orberad_demo_bot"
ALICE, BOB = 700100200, 700100201
TAGS = {"b", "i", "u", "s", "code", "pre", "a"}
CHECKED = ("sendMessage", "editMessageText", "editMessageReplyMarkup", "sendPhoto")


def make_token() -> str:
    letters = string.ascii_letters + string.digits
    return "1234567:" + "".join(secrets.choice(letters) for _ in range(35))


def units(text: str) -> int:
    """Length as Telegram counts it: UTF-16 code units."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


class BadRequest(Exception):
    pass


class _Entities(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.open: list[str] = []
        self.plain: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag not in TAGS:
            raise BadRequest(f"can't parse entities: unsupported tag {tag}")
        self.open.append(tag)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            raise BadRequest("can't parse entities: unmatched end tag")

    def handle_startendtag(self, tag, attrs):
        raise BadRequest("can't parse entities: empty tag")

    def handle_data(self, data):
        self.plain.append(data)

    def handle_comment(self, data):
        raise BadRequest("can't parse entities: comment")

    def handle_decl(self, decl):
        raise BadRequest("can't parse entities: declaration")


def plain_of(text: str) -> str:
    """What the person reads of a parse_mode=HTML message; BadRequest when Telegram would not."""
    parser = _Entities()
    stripped = text
    for tag in TAGS:
        stripped = stripped.replace(f"<{tag}>", "").replace(f"</{tag}>", "")
        stripped = stripped.replace(f"<{tag} ", "")
    if "<" in stripped:
        raise BadRequest("can't parse entities: unescaped <")
    parser.feed(text)
    parser.close()
    if parser.open:
        raise BadRequest("can't parse entities: unclosed tag")
    return "".join(parser.plain)


def _markup(raw: str | None) -> list[list[dict]]:
    if not raw:
        return []
    rows = json.loads(raw).get("inline_keyboard") or []
    for button in (b for row in rows for b in row):
        if not button.get("text"):
            raise BadRequest("button text is empty")
        if "url" in button:
            if not button["url"].startswith(("http://", "https://")):
                raise BadRequest("Wrong HTTP URL")
            if "//localhost" in button["url"] or "//127." in button["url"]:
                raise BadRequest("Wrong HTTP URL")
        elif not 1 <= len(button.get("callback_data", "").encode()) <= 64:
            raise BadRequest("BUTTON_DATA_INVALID")
    return rows


class Person:
    def __init__(self, server: FakeBotApi, user_id: int, name: str):
        self.server, self.id, self.name = server, user_id, name

    def _from(self) -> dict:
        return {"id": self.id, "is_bot": False, "first_name": self.name}

    def _chat(self) -> dict:
        return {"id": self.id, "type": "private", "first_name": self.name}

    def message(self, text: str = "", *, reply_to: int | None = None, date=None, **extra) -> dict:
        """A message object of this person's chat, not yet queued."""
        mid = self.server.next_message_id()
        message = {
            "message_id": mid,
            "from": self._from(),
            "chat": self._chat(),
            "date": int(time.time() if date is None else date),
        }
        if text:
            message["text"] = text
        if reply_to is not None:
            old = self.server.chat(self.id).get(reply_to)
            message["reply_to_message"] = {
                "message_id": reply_to,
                "text": old["plain"] if old else "",
            }
        message.update(extra)
        self.server.chat(self.id)[mid] = {
            "plain": text,
            "text": text,
            "markup": [],
            "bot": False,
            "date": message["date"],
        }
        return message

    def says(self, text: str = "", **kwargs) -> int:
        message = self.message(text, **kwargs)
        self.server.push({"message": message})
        return message["message_id"]

    def sends_photo(self, data: bytes, caption: str = "", **kwargs) -> int:
        file_id = self.server.add_file(data)
        photo = [{"file_id": file_id, "file_size": len(data), "width": 90, "height": 60}]
        if caption:
            kwargs["caption"] = caption
        return self.says("", photo=photo, **kwargs)

    def button(self, label: str, message_id: int | None = None) -> tuple[int, str]:
        """(message id, callback data) of the newest button that reads `label`."""
        chat = self.server.chat(self.id)
        ids = [message_id] if message_id else sorted(chat, reverse=True)
        for mid in ids:
            for button in (b for row in chat[mid]["markup"] for b in row):
                if button["text"] == label and "callback_data" in button:
                    return mid, button["callback_data"]
        raise AssertionError(f"no button {label!r}: {self.screen()}")

    def press(self, data: str, message_id: int, callback_id: str | None = None) -> str:
        """Queue a tap with exactly this data on this message; returns the query's id."""
        callback_id = callback_id or secrets.token_hex(8)
        found = self.server.chat(self.id).get(message_id, {})
        message = {
            "message_id": message_id,
            "chat": self._chat(),
            "date": int(found.get("date", time.time())),
            "from": {"id": BOT_ID, "is_bot": True, "first_name": "bot"},
        }
        query = {"id": callback_id, "from": self._from(), "message": message, "data": data}
        self.server.push({"callback_query": query})
        return callback_id

    def taps(self, label: str, message_id: int | None = None, callback_id: str | None = None):
        mid, data = self.button(label, message_id)
        return self.press(data, mid, callback_id)

    # what this chat shows

    def messages(self) -> list[dict]:
        """The bot's messages in this chat, oldest first."""
        chat = self.server.chat(self.id)
        return [dict(chat[mid], mid=mid) for mid in sorted(chat) if chat[mid]["bot"]]

    def last(self) -> dict:
        return self.messages()[-1]

    def buttons(self, message_id: int | None = None) -> list[str]:
        found = self.server.chat(self.id)[message_id] if message_id else self.last()
        return [b["text"] for row in found["markup"] for b in row]

    def screen(self) -> str:
        return "\n---\n".join(
            m["plain"] + "".join(f"\n[{b['text']}]" for row in m["markup"] for b in row)
            for m in self.messages()
        )


class FakeBotApi:
    def __init__(self, port: int = 0, token: str | None = None):
        self.token = token or make_token()
        self.bot = {"id": BOT_ID, "is_bot": True, "first_name": "Demo", "username": BOT_NAME}
        self.requests: list[dict] = []
        self.toasts: dict[str, str] = {}  # callback id -> text shown
        self.commands: list = []
        self._chats: dict[int, dict] = {}
        self._updates: list[dict] = []
        self._files: dict[str, bytes] = {}
        self._faults: dict[str, list] = {}
        self._mid = 100
        self._uid = 5000
        self._polling = 0
        self._closed = False
        self.changed = threading.Condition(threading.RLock())
        self.alice = Person(self, ALICE, "Alice")
        self.bob = Person(self, BOB, "Bob")
        handler = type("Handler", (_Handler,), {"api": self})
        self.http = ThreadingHTTPServer(("127.0.0.1", port), handler)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}"
        self._thread = threading.Thread(target=self.http.serve_forever, daemon=True)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_exc):
        self.close()

    def close(self):
        with self.changed:
            self._closed = True
            self.changed.notify_all()
        self.http.shutdown()
        self.http.server_close()
        self._thread.join(5)

    # -- for tests -----------------------------------------------------------------------------

    def person(self, user_id: int, name: str) -> Person:
        return Person(self, user_id, name)

    def chat(self, chat_id: int) -> dict:
        with self.changed:
            return self._chats.setdefault(int(chat_id), {})

    def next_message_id(self) -> int:
        with self.changed:
            self._mid += 1
            return self._mid

    def add_file(self, data: bytes) -> str:
        with self.changed:
            file_id = f"file_{len(self._files) + 1}"
            self._files[file_id] = data
            return file_id

    def push(self, update: dict) -> int:
        """Queue a raw update; returns its id."""
        with self.changed:
            self._uid += 1
            self._updates.append({"update_id": self._uid, **update})
            self.changed.notify_all()
            return self._uid

    def fault(self, method: str, status: int = 500, body=None, times: int = 1, headers=None):
        """The next `times` calls of `method` answer this. body: dict, str or bytes."""
        with self.changed:
            self._faults.setdefault(method, []).append([status, body, times, headers or {}])
            self.changed.notify_all()

    def calls(self, method: str) -> list[dict]:
        with self.changed:
            return [r for r in self.requests if r["method"] == method]

    def sent_to(self, chat_id: int) -> list[dict]:
        """Every request that names this chat."""
        with self.changed:
            return [r for r in self.requests if r["fields"].get("chat_id") == str(chat_id)]

    def everything(self) -> str:
        """All that ever reached the stand-in, as one text (for canary searches)."""
        with self.changed:
            return json.dumps(
                [[r["method"], r["fields"], sorted(r["files"])] for r in self.requests],
                ensure_ascii=False,
            )

    def wait(self, predicate, timeout: float = 10.0):
        """The first truthy `predicate()`; AssertionError after `timeout` seconds."""
        deadline = time.monotonic() + timeout
        while True:
            with self.changed:
                if found := predicate():
                    return found
                left = deadline - time.monotonic()
                if left <= 0:
                    raise AssertionError("waited in vain; requests: " + self.everything()[-3000:])
                self.changed.wait(min(left, 0.05))

    @property
    def pending_updates(self) -> int:
        with self.changed:
            return len(self._updates)

    # -- the service ---------------------------------------------------------------------------

    def take_fault(self, method: str):
        with self.changed:
            queue = self._faults.get(method)
            if not queue:
                return None
            status, body, times, headers = queue[0]
            queue[0][2] = times - 1
            if queue[0][2] <= 0:
                queue.pop(0)
            return status, body, headers

    def get_updates(self, fields: dict) -> list:
        offset, timeout = int(fields.get("offset") or 0), float(fields.get("timeout") or 0)
        with self.changed:
            if self._polling:
                raise Conflict("terminated by other getUpdates request")
            self._polling += 1
            try:
                deadline = time.monotonic() + timeout
                while True:
                    self._updates = [u for u in self._updates if u["update_id"] >= offset]
                    if self._updates or self._closed or time.monotonic() >= deadline:
                        return copy.deepcopy(self._updates[:50])
                    self.changed.wait(0.05)
            finally:
                self._polling -= 1

    def _existing(self, fields: dict) -> dict:
        message = self.chat(int(fields["chat_id"])).get(int(fields["message_id"]))
        if not message or not message["bot"]:
            raise BadRequest("message to edit not found")
        return message

    def _checked_text(self, fields: dict, key: str, limit: int) -> tuple[str, str]:
        text = fields.get(key, "")
        plain = plain_of(text) if fields.get("parse_mode") == "HTML" else text
        if units(plain) > limit:
            raise BadRequest("message is too long")
        return text, plain

    def _store(self, chat_id: int, text: str, plain: str, markup: list, photo=None) -> dict:
        mid = self.next_message_id()
        self.chat(chat_id)[mid] = {
            "text": text,
            "plain": plain,
            "markup": markup,
            "bot": True,
            "date": int(time.time()),
            "photo": photo,
        }
        return {"message_id": mid, "chat": {"id": chat_id, "type": "private"}}

    def do(self, method: str, fields: dict, files: dict):
        with self.changed:
            if method == "getMe":
                return dict(self.bot)
            if method == "sendMessage":
                text, plain = self._checked_text(fields, "text", 4096)
                if not plain.strip():
                    raise BadRequest("message text is empty")
                markup = _markup(fields.get("reply_markup"))
                return self._store(int(fields["chat_id"]), text, plain, markup)
            if method == "sendPhoto":
                text, plain = self._checked_text(fields, "caption", 1024)
                markup = _markup(fields.get("reply_markup"))
                return self._store(int(fields["chat_id"]), text, plain, markup, files.get("photo"))
            if method in ("editMessageText", "editMessageReplyMarkup"):
                message = self._existing(fields)
                markup = _markup(fields.get("reply_markup"))
                text, plain = message["text"], message["plain"]
                if method == "editMessageText":
                    text, plain = self._checked_text(fields, "text", 4096)
                if text == message["text"] and markup == message["markup"]:
                    raise BadRequest("message is not modified")
                message.update(text=text, plain=plain, markup=markup)
                return True
            if method == "deleteMessage":
                if self.chat(int(fields["chat_id"])).pop(int(fields["message_id"]), None) is None:
                    raise BadRequest("message to delete not found")
                return True
            if method == "answerCallbackQuery":
                if fields["callback_query_id"] in self.toasts:
                    raise BadRequest("query is too old or already answered")
                self.toasts[fields["callback_query_id"]] = fields.get("text", "")
                return True
            if method == "setMyCommands":
                self.commands = json.loads(fields["commands"])
                return True
            if method == "getFile":
                data = self._files.get(fields.get("file_id"))
                if data is None:
                    raise BadRequest("invalid file_id")
                return {"file_path": f"photos/{fields['file_id']}.jpg", "file_size": len(data)}
            raise NotFound(f"no method {method}")


class Conflict(BadRequest):
    pass


class NotFound(BadRequest):
    pass


class _Handler(BaseHTTPRequestHandler):
    api: FakeBotApi

    def log_message(self, *_args):
        pass

    def _send(self, status: int, body: bytes, ctype="application/json", headers=None):
        try:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass  # the client gave up

    def _json(self, status: int, value):
        self._send(status, json.dumps(value).encode())

    def _fields(self) -> tuple[dict, dict]:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        ctype = self.headers.get("Content-Type", "")
        if not ctype.startswith("multipart/form-data"):
            raise BadRequest("multipart expected")
        head = f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode()
        fields, files = {}, {}
        for part in BytesParser(policy=email_policy).parsebytes(head + body).iter_parts():
            name = part.get_param("name", header="content-disposition")
            data = part.get_payload(decode=True) or b""
            if part.get_filename():
                files[name] = data
            else:
                fields[name] = data.decode("utf-8", "replace")
        return fields, files

    def do_GET(self):
        api = self.api
        if self.path == "/":
            return self._send(200, _page(api).encode(), "text/html; charset=utf-8")
        api.requests.append({"method": "file", "fields": {}, "files": {}, "path": self.path})
        fault = api.take_fault("file")
        if fault:
            return self._fault(*fault)
        prefix = f"/file/bot{api.token}/photos/"
        data = api._files.get(self.path.removeprefix(prefix).removesuffix(".jpg"))
        if not self.path.startswith(prefix) or data is None:
            return self._json(404, {"ok": False, "description": "Not Found"})
        return self._send(200, data, "application/octet-stream")

    def _fault(self, status, body, headers):
        if body == "endless":
            self.send_response(status)
            self.end_headers()
            try:
                while not self.api._closed:
                    self.wfile.write(b"x" * 65536)
            except OSError:
                return
            return
        if body is None:
            body = {"ok": False, "error_code": status, "description": "a fault of the stand-in"}
        if isinstance(body, dict):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self._send(status, body, headers=headers)

    def do_POST(self):
        api = self.api
        if self.path.startswith("/person/"):
            return self._person()
        head, _, method = self.path.rpartition("/")
        if head != f"/bot{api.token}":
            api.requests.append({"method": method, "fields": {}, "files": {}, "path": self.path})
            return self._json(401, {"ok": False, "description": "Unauthorized"})
        try:
            fields, files = self._fields()
            record = {"method": method, "fields": fields, "files": files, "path": self.path}
            record["at"] = time.monotonic()
            with api.changed:
                api.requests.append(record)
                api.changed.notify_all()
            if fault := api.take_fault(method):
                record["failed"] = fault[0]
                return self._fault(*fault)
            if method == "getUpdates":
                result = api.get_updates(fields)
            else:
                result = api.do(method, fields, files)
            record["result"] = result
            with api.changed:
                api.changed.notify_all()
            return self._json(200, {"ok": True, "result": result})
        except (BadRequest, KeyError, ValueError) as error:
            status = 409 if isinstance(error, Conflict) else 400
            status = 404 if isinstance(error, NotFound) else status
            record["failed"] = status
            said = f"Bad Request: {error}" if status == 400 else str(error)
            return self._json(status, {"ok": False, "description": said})

    def _person(self):
        """The page for a person at the keyboard."""
        length = int(self.headers.get("Content-Length") or 0)
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode()).items()}
        person = self.api.alice
        if self.path == "/person/say" and form.get("text"):
            person.says(form["text"], reply_to=int(form.get("reply_to") or 0) or None)
        elif self.path == "/person/tap":
            person.press(form.get("data", ""), int(form.get("mid") or 0))
        time.sleep(0.5)
        self._send(303, b"", headers={"Location": "/"})


def _page(api: FakeBotApi) -> str:
    """The chat as text nodes and forms: nothing the plugin sends is run as markup."""
    esc = html.escape
    out = [
        "<!doctype html><meta charset=utf-8><title>Stand-in chat</title>",
        "<meta name=viewport content='width=device-width'>",
        "<style>body{font:16px system-ui;max-width:40em;margin:auto;padding:1em}",
        "pre{white-space:pre-wrap;background:#eee;padding:.5em}button{margin:.2em;padding:.5em}",
        "form{display:inline}</style><h1>Stand-in chat of Alice</h1>",
    ]
    for message in api.alice.messages():
        out.append(f"<pre>#{message['mid']}\n{esc(message['plain'])}</pre>")
        for button in (b for row in message["markup"] for b in row):
            if "callback_data" not in button:
                out.append(f"<a href='{esc(button['url'])}'>{esc(button['text'])}</a> ")
                continue
            out.append(
                "<form method=post action=/person/tap>"
                f"<input type=hidden name=mid value={message['mid']}>"
                f"<input type=hidden name=data value='{esc(button['callback_data'])}'>"
                f"<button>{esc(button['text'])}</button></form>"
            )
    out.append(
        "<p><form method=post action=/person/say><input name=text placeholder=Message autofocus>"
        "<input name=reply_to placeholder='Reply to #' size=8><button>Send</button></form> "
        "<a href=/>Reload</a>"
    )
    return "".join(out)


def main() -> None:
    parser = argparse.ArgumentParser(description="A stand-in Bot API on 127.0.0.1.")
    parser.add_argument("--port", type=int, default=8099)
    parser.add_argument("--token-file", type=Path, required=True, help="written with mode 600")
    args = parser.parse_args()
    api = FakeBotApi(args.port)
    args.token_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(args.token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as file:
        os.fchmod(file.fileno(), 0o600)
        file.write(api.token + "\n")
    print(f"Bot API: {api.url}\nChat:    {api.url}/\nToken written to {args.token_file}")
    with api, contextlib.suppress(KeyboardInterrupt):
        threading.Event().wait()


if __name__ == "__main__":
    main()
