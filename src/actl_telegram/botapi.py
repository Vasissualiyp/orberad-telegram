"""The Bot API client. POST only, to one configured address.

The token is part of the URL path and nothing else: no exception, log line or repr holds the URL,
and what the server says is stripped of the token and of secrets before it is passed on. No
redirect is followed and no proxy of the environment is used. A method that names a chat takes a
`Link`, never a number: which chat that is, and whether the link still holds, is asked anew.
"""

from __future__ import annotations

import http.client
import json
import logging
import secrets
import ssl
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from agentctl_core.kernel import redact

MSG_MAX = 4096
CAPTION_MAX = 1024
CALLBACK_MAX = 64
MIN_INTERVAL = 1.0
TIMEOUT = 11.0  # a server that stops does not wait longer for a request
ANSWER_MAX = 4 * 1024 * 1024
FILE_MAX = 10 * 1024 * 1024
RETRY_AFTER_MAX = 300
SENDS = ("sendMessage", "sendPhoto")


class BotError(RuntimeError):
    """`status` is the HTTP status, 0 when no usable answer came. Never holds a URL."""

    def __init__(self, method: str, status: int, description: str, retry_after: int = 0):
        super().__init__(f"{method}: {status or 'no answer'}: {description}")
        self.method, self.status = method, status
        self.description, self.retry_after = description, retry_after


class Unlinked(BotError):
    """The chat is not linked (any more): nothing was sent."""

    def __init__(self, method: str):
        super().__init__(method, 0, "the chat is not linked")


def keyboard(buttons) -> dict | None:
    """Rows of (label, callback_data) -> Telegram ``reply_markup`` dict. A (label, {"url": ...})
    pair is a button that opens an address."""
    if not buttons:
        return None
    rows = []
    for row in buttons:
        out = []
        for text, data in row:
            if isinstance(data, dict):
                out.append({"text": str(text), "url": str(data["url"])})
                continue
            if not 0 < len(str(data).encode()) <= CALLBACK_MAX:
                raise ValueError(f"callback_data is 1 to {CALLBACK_MAX} bytes: {data!r}")
            out.append({"text": str(text), "callback_data": str(data)})
        rows.append(out)
    return {"inline_keyboard": rows}


def _multipart(fields: dict[str, str], files: dict[str, tuple[str, bytes]]) -> tuple[bytes, str]:
    """(body, content type). `files`: name -> (file name, bytes)."""
    boundary = secrets.token_hex(16)
    parts = []
    for name, value in fields.items():
        head = f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
        parts.append(head.encode() + value.encode("utf-8", "replace") + b"\r\n")
    for name, (filename, data) in files.items():
        head = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
            f'filename="{filename}"\r\nContent-Type: application/octet-stream\r\n\r\n'
        )
        parts.append(head.encode() + data + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class Bot:
    """`resolve(link)` gives the chat id of a link that still holds, else None."""

    def __init__(
        self,
        token: str,
        base: str,
        *,
        resolve: Callable[[Any], int | None],
        stop: threading.Event | None = None,
        log: logging.Logger | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self._token, self._resolve = token, resolve
        parts = urlsplit(base)
        self._scheme, self._host, self._port = parts.scheme, parts.hostname, parts.port
        self._prefix = parts.path.rstrip("/")
        self._stop = stop or threading.Event()
        self._log = log or logging.getLogger("actl.telegram")
        self._monotonic = monotonic
        self._sleep = sleep or self._stop.wait
        self._paused_until = 0.0  # 429: every send waits
        self._last: dict[int, float] = {}
        self._chats: dict[int, threading.Lock] = {}
        self._guard = threading.Lock()
        self._warned = -3600.0

    def __repr__(self) -> str:
        return "Bot(<token hidden>)"

    # -- transport -----------------------------------------------------------------------------

    def _clean(self, text: object) -> str:
        return redact.text(str(text).replace(self._token, "‹token›"))[:300]

    def _connect(self, timeout: float) -> http.client.HTTPConnection:
        if self._scheme == "https":
            context = ssl.create_default_context()
            return http.client.HTTPSConnection(
                self._host, self._port, timeout=timeout, context=context
            )
        return http.client.HTTPConnection(self._host, self._port, timeout=timeout)

    def _fetch(
        self,
        verb: str,
        path: str,
        body: bytes | None,
        ctype: str,
        *,
        limit: int,
        timeout: float,
        name: str,
    ) -> tuple[int, bytes]:
        """(status, body) of one request, bounded in bytes and in time."""
        deadline = self._monotonic() + timeout
        connection = self._connect(timeout)
        try:
            headers = {"Content-Type": ctype} if ctype else {}
            connection.request(verb, self._prefix + path, body=body, headers=headers)
            answer = connection.getresponse()
            found = bytearray()
            while chunk := answer.read1(65536):
                found += chunk
                if len(found) > limit:
                    raise BotError(name, 0, "the answer is too large")
                if self._monotonic() > deadline:
                    raise BotError(name, 0, "the answer took too long")
            return answer.status, bytes(found)
        except BotError:
            raise
        except Exception as error:  # its text may hold the URL, so only its name is kept
            raise BotError(name, 0, f"network: {type(error).__name__}") from None
        finally:
            connection.close()

    def _once(self, method: str, body: bytes, ctype: str, timeout: float) -> Any:
        path = f"/bot{self._token}/{method}"
        status, raw = self._fetch(
            "POST", path, body, ctype, limit=ANSWER_MAX, timeout=timeout, name=method
        )
        try:
            answer = json.loads(raw.decode("utf-8", "replace"))
            ok = {True: True, False: False}[answer["ok"]]
        except (ValueError, TypeError, KeyError, RecursionError):
            raise BotError(method, status, "the answer is not JSON of the Bot API") from None
        if ok and status == 200:
            return answer.get("result")
        retry = 0
        extra = answer.get("parameters")
        if status == 429:
            try:
                retry = int(extra["retry_after"])
            except (TypeError, KeyError, ValueError, OverflowError):
                retry = 1
            retry = min(max(retry, 1), RETRY_AFTER_MAX)
        raise BotError(method, status, self._clean(answer.get("description", "error")), retry)

    def _wait(self, chat: int) -> None:
        """One request at a time to one chat, a second apart; nothing while a 429 holds."""
        free = self._last.get(chat, -MIN_INTERVAL) + MIN_INTERVAL
        while (wait := max(self._paused_until, free) - self._monotonic()) > 0:
            self._sleep(wait)
            if self._stop.is_set():
                break
        self._last[chat] = self._monotonic()

    def _dropped(self, error: BotError) -> None:
        if self._monotonic() - self._warned >= 60:
            self._warned = self._monotonic()
            self._log.warning("a request to Telegram failed: %s", error)

    def _attempts(self, link, chat: int | None, method: str, body: bytes, ctype: str, *, timeout):
        limited = False
        tries = 0
        while True:
            if chat is not None:
                self._wait(chat)
                if self._resolve(link) != chat:  # the link ended while this waited
                    raise Unlinked(method)
            try:
                return self._once(method, body, ctype, timeout)
            except BotError as error:
                if error.status == 429:
                    self._paused_until = self._monotonic() + error.retry_after
                    if chat is not None and not limited and not self._stop.is_set():
                        limited = True
                        continue
                tries += 1
                lost = error.status == 0 or error.status >= 500
                if lost and method in SENDS and tries < 2 and not self._stop.is_set():
                    continue
                if lost or error.status == 429:
                    self._dropped(error)
                raise

    def call(
        self,
        method: str,
        fields: dict | None = None,
        files: dict | None = None,
        *,
        urgent: bool = False,
        timeout: float = TIMEOUT,
    ) -> Any:
        """POST one method. `fields["chat_id"]` is a Link. `urgent`: no wait for the chat."""
        fields = dict(fields or {})
        link = chat = None
        if "chat_id" in fields:
            link = fields["chat_id"]
            if isinstance(link, int | str):
                raise TypeError("a chat is named by its Link")
            chat = self._resolve(link)
            if chat is None:
                raise Unlinked(method)
            fields["chat_id"] = chat
        body, ctype = _multipart(
            {k: v if isinstance(v, str) else json.dumps(v) for k, v in fields.items()},
            files or {},
        )
        if chat is None or urgent:
            return self._attempts(None, None, method, body, ctype, timeout=timeout)
        with self._guard:
            lock = self._chats.setdefault(chat, threading.Lock())
        with lock:
            return self._attempts(link, chat, method, body, ctype, timeout=timeout)

    # -- methods -------------------------------------------------------------------------------

    def _message(self, fields: dict, buttons) -> dict:
        if markup := keyboard(buttons):
            fields["reply_markup"] = markup
        return fields

    def _sent(self, method: str, fields: dict, files: dict | None = None) -> int:
        """The id of the message that was made."""
        answer = self.call(method, fields, files)
        try:
            return int(answer["message_id"])
        except (TypeError, KeyError, ValueError):
            raise BotError(method, 200, "no message id") from None

    def send(self, link, text: str, buttons=None) -> int:
        """One HTML message; returns its id."""
        fields = {
            "chat_id": link,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        return self._sent("sendMessage", self._message(fields, buttons))

    def edit(self, link, message_id: int, text: str, buttons=None) -> bool:
        """Edit text and keyboard. False when Telegram says nothing changed."""
        fields = {
            "chat_id": link,
            "message_id": message_id,
            "text": text,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
            "reply_markup": keyboard(buttons) or {"inline_keyboard": []},
        }
        return self._unchanged("editMessageText", fields)

    def edit_buttons(self, link, message_id: int, buttons=None) -> bool:
        fields = {
            "chat_id": link,
            "message_id": message_id,
            "reply_markup": keyboard(buttons) or {"inline_keyboard": []},
        }
        return self._unchanged("editMessageReplyMarkup", fields)

    def _unchanged(self, method: str, fields: dict) -> bool:
        try:
            self.call(method, fields)
            return True
        except BotError as error:
            if "not modified" in error.description:
                return False
            raise

    def delete(self, link, message_id: int) -> bool:
        """Delete one of the bot's own messages; False when Telegram refuses."""
        try:
            self.call("deleteMessage", {"chat_id": link, "message_id": message_id})
            return True
        except BotError:
            return False

    def answer_callback(self, callback_id: str, text: str = "", alert: bool = False) -> bool:
        """Stop the button spinner. Never raises."""
        fields = {"callback_query_id": callback_id}
        if text:
            fields["text"] = text[:200]
        if alert:
            fields["show_alert"] = True
        try:
            self.call("answerCallbackQuery", fields, urgent=True)
            return True
        except BotError as error:
            self._dropped(error)
            return False

    def send_photo(self, link, png: bytes, caption: str = "", buttons=None) -> int:
        fields = {"chat_id": link, "parse_mode": "HTML", "caption": caption}
        photo = {"photo": ("screen.png", png)}
        return self._sent("sendPhoto", self._message(fields, buttons), photo)

    def get_file(self, file_id: str, limit: int = FILE_MAX) -> bytes:
        info = self.call("getFile", {"file_id": file_id})
        path = str((info or {}).get("file_path") or "")
        parts = path.split("/")
        plain = all(p not in ("", ".", "..") and p.isprintable() and " " not in p for p in parts)
        if not plain or any(c in path for c in "?#%\\"):
            raise BotError("getFile", 0, "no usable file path")
        if int((info or {}).get("file_size") or 0) > limit:
            raise BotError("getFile", 0, "the file is too large")
        status, data = self._fetch(
            "GET",
            f"/file/bot{self._token}/{path}",
            None,
            "",
            limit=limit,
            timeout=TIMEOUT * 2,
            name="getFile",
        )
        if status != 200:
            raise BotError("getFile", status, "the file cannot be fetched")
        return data

    def updates(self, offset: int, timeout: int) -> list:
        """Long poll; the whole request ends within `timeout` + 1.5 s."""
        fields = {
            "offset": offset,
            "timeout": timeout,
            "limit": 50,
            "allowed_updates": ["message", "callback_query"],
        }
        found = self.call("getUpdates", fields, timeout=timeout + 1.5 if timeout else TIMEOUT)
        if not isinstance(found, list):
            raise BotError("getUpdates", 200, "no list of updates")
        return found

    def me(self) -> dict:
        found = self.call("getMe")
        if not isinstance(found, dict) or not isinstance(found.get("id"), int):
            raise BotError("getMe", 200, "no bot")
        return found

    def set_commands(self, commands) -> None:
        """commands: [(name, description), ...]."""
        listed = [{"command": c, "description": d[:256]} for c, d in commands]
        self.call("setMyCommands", {"commands": listed})
