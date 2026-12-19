"""Отправка сообщений в Telegram через Bot API (только стандартная библиотека)."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request

API = "https://api.telegram.org/bot{token}/{method}"


def _call(token: str, method: str, params: dict | None = None, timeout: float = 10) -> dict:
    data = urllib.parse.urlencode(params or {}).encode()
    req = urllib.request.Request(API.format(token=token, method=method), data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())


def send(token: str, chat_id: str, text: str) -> bool:
    try:
        return bool(_call(token, "sendMessage", {"chat_id": chat_id, "text": text}).get("ok"))
    except Exception as e:
        print(f"[telegram] не удалось отправить сообщение: {e}")
        return False


def find_chat_ids(token: str) -> list[tuple[str, str]]:
    """Список (chat_id, имя) из последних сообщений боту. Сначала напиши боту /start."""
    res = _call(token, "getUpdates")
    out = {}
    for upd in res.get("result", []):
        msg = upd.get("message") or upd.get("channel_post") or {}
        chat = msg.get("chat") or {}
        if "id" in chat:
            name = chat.get("username") or chat.get("title") or chat.get("first_name") or ""
            out[str(chat["id"])] = name
    return list(out.items())
