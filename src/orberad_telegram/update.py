"""One inbound Telegram update, normalised, and who may be heard at all.

``parse(dict) -> Update | None``; None means "drop": anything but a person in their own private
chat with the bot, or malformed. Whether that person is linked is asked afterwards.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REPLY_TEXT_MAX = 1000
TEXT_MAX = 8192
DATA_MAX = 64
_FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")


@dataclass(frozen=True)
class Update:
    kind: str = "message"  # "message" | "callback"
    update_id: int = 0
    user_id: int = 0  # also the id of the private chat
    message_id: int = 0  # of a callback: the message the button is on
    text: str = ""  # text, or the caption of a photo
    image_file_ids: tuple[str, ...] = ()
    other_media: bool = False  # a file, voice and the like: not passed on
    date: int = 0
    reply_to: int = 0  # message id replied to
    callback_id: str = ""
    data: str = ""
    forwarded: bool = False
    name: str = ""  # first name, for the name of the linked device

    def age(self, now: float) -> float:
        """Seconds since Telegram stamped the message (0 if unknown)."""
        return max(0.0, now - self.date) if self.date else 0.0


def _int(v) -> int:
    return v if isinstance(v, int) and not isinstance(v, bool) else 0


def _text(v, cap: int = TEXT_MAX) -> str:
    return v[:cap] if isinstance(v, str) else ""


def _person(sender, chat) -> int:
    """The user id when this is a person in the private chat with the bot, else 0."""
    if not isinstance(sender, dict) or not isinstance(chat, dict):
        return 0
    user = _int(sender.get("id"))
    if sender.get("is_bot") is not False or chat.get("type") != "private":
        return 0
    return user if user > 0 and chat.get("id") == user else 0


def _photo(sizes) -> tuple[str, ...]:
    """The largest size of a photo, when its id is a plain one."""
    if not isinstance(sizes, list):
        return ()
    found = [s for s in sizes if isinstance(s, dict) and isinstance(s.get("file_id"), str)]
    if not found:
        return ()
    best = max(found, key=lambda s: _int(s.get("width")) * _int(s.get("height")))
    return (best["file_id"],) if _FILE_ID.fullmatch(best["file_id"]) else ()


def _message(message: dict, update_id: int) -> Update | None:
    sender = message.get("from")
    user = _person(sender, message.get("chat"))
    if not user or "sender_chat" in message or "via_bot" in message:
        return None
    reply = message.get("reply_to_message")
    forwarded = ("forward_origin", "forward_date", "forward_from", "forward_from_chat")
    media = ("document", "voice", "audio", "video", "video_note", "animation", "sticker")
    return Update(
        kind="message",
        update_id=update_id,
        user_id=user,
        message_id=_int(message.get("message_id")),
        text=_text(message.get("text") or message.get("caption")),
        image_file_ids=_photo(message.get("photo")),
        other_media=any(key in message for key in media),
        date=_int(message.get("date")),
        reply_to=_int(reply.get("message_id")) if isinstance(reply, dict) else 0,
        forwarded=any(key in message for key in forwarded),
        name=_text(sender.get("first_name"), 64),
    )


def _callback(query: dict, update_id: int) -> Update | None:
    message = query.get("message")
    if not isinstance(message, dict):
        return None
    sender = query.get("from")
    user = _person(sender, message.get("chat"))
    callback_id, data = query.get("id"), query.get("data")
    if not user or not isinstance(callback_id, str) or not callback_id or not isinstance(data, str):
        return None
    if len(data.encode("utf-8", "replace")) > DATA_MAX:
        return None
    return Update(
        kind="callback",
        update_id=update_id,
        user_id=user,
        message_id=_int(message.get("message_id")),
        callback_id=callback_id[:128],
        data=data,
        name=_text(sender.get("first_name"), 64),
    )


def parse(raw) -> Update | None:
    if not isinstance(raw, dict):
        return None
    update_id = _int(raw.get("update_id"))
    if isinstance(message := raw.get("message"), dict):
        return _message(message, update_id)
    if isinstance(query := raw.get("callback_query"), dict):
        return _callback(query, update_id)
    return None
