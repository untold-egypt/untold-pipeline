"""Telegram transport, locked to one person.

The bot answers exactly one Telegram user. Anything else is dropped here, before
any caller sees it, so a stranger who finds the bot gets silence: no reply, no
topic started, no error message. The id is not a secret and lives in the series
config; TELEGRAM_ALLOWED_USER_ID overrides it if it ever has to change.
"""
import os

import requests

BASE = "https://api.telegram.org/bot{token}/{method}"

# The only Telegram user this bot will ever answer (Omer, set 11 Dec 2026).
ALLOWED_USER_ID = int(os.environ.get("TELEGRAM_ALLOWED_USER_ID", "2127606842"))


def _allowed(message):
    """True only when both the chat and the sender are the allowed user."""
    chat = (message.get("chat") or {}).get("id")
    sender = (message.get("from") or {}).get("id")
    return str(chat) == str(ALLOWED_USER_ID) and str(sender) == str(ALLOWED_USER_ID)


def _call(token, method, **payload):
    r = requests.post(BASE.format(token=token, method=method), json=payload, timeout=40)
    data = r.json()
    if not data.get("ok"):
        raise RuntimeError("telegram %s failed: %s" % (method, data))
    return data["result"]


def send(token, chat_id, text):
    if str(chat_id) != str(ALLOWED_USER_ID):
        raise RuntimeError("refusing to send to a chat that is not the allowed user")
    return _call(token, "sendMessage", chat_id=chat_id, text=text,
                 disable_web_page_preview=False)


def updates(token, offset=None, timeout=0):
    """Fetch updates and drop every one that is not from the allowed user.

    Dropped updates still advance the offset, so a stranger's message is consumed
    and never replayed.
    """
    payload = {"timeout": timeout, "allowed_updates": ["message"]}
    if offset:
        payload["offset"] = offset
    msgs = _call(token, "getUpdates", **payload)
    return [m for m in msgs if _allowed(m.get("message") or {})]


def wait_for_trigger(token, chat_id, trigger_word, offset=None, poll_seconds=0):
    if str(chat_id) != str(ALLOWED_USER_ID):
        raise RuntimeError("refusing to poll for a chat that is not the allowed user")
    msgs = updates(token, offset=offset, timeout=poll_seconds)
    new_offset = offset
    found = None
    for m in msgs:
        new_offset = m["update_id"] + 1
        msg = m.get("message") or {}
        text = (msg.get("text") or "").strip()
        if text.startswith(trigger_word):
            found = text
    return new_offset, found
