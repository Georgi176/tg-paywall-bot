from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from typing import Any

from .router import BotResponse, PaywallBotRouter

logger = logging.getLogger(__name__)


class TelegramPaywallClient:
    """Telegram Bot API client with private channel invite & kick helpers."""

    def __init__(self, token: str, router: PaywallBotRouter, channel_id: str = "", timeout: int = 25) -> None:
        self.base_url = f"https://api.telegram.org/bot{token}"
        self.router = router
        self.channel_id = channel_id
        self.timeout = timeout

    def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{self.base_url}/{method}",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout + 10) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        if not body.get("ok"):
            raise RuntimeError(f"Telegram API error ({method}): {body}")
        return body

    def create_single_use_invite(self) -> str | None:
        if not self.channel_id:
            return None
        res = self._call(
            "createChatInviteLink",
            {"chat_id": self.channel_id, "member_limit": 1},
        )
        return str(res["result"]["invite_link"])

    def kick_expired_member(self, user_id: int) -> None:
        if not self.channel_id:
            return
        self._call("banChatMember", {"chat_id": self.channel_id, "user_id": user_id})
        self._call("unbanChatMember", {"chat_id": self.channel_id, "user_id": user_id, "only_if_banned": True})

    def send_response(self, chat_id: int, resp: BotResponse) -> None:
        payload: dict[str, Any] = {"chat_id": chat_id, "text": resp.text, "parse_mode": "Markdown"}
        markup = resp.to_reply_markup()
        if markup:
            payload["reply_markup"] = markup
        self._call("sendMessage", payload)

    def run_forever(self) -> None:
        offset = 0
        logger.info("Starting Telegram Paywall Bot...")
        while True:
            try:
                res = self._call("getUpdates", {"offset": offset, "timeout": self.timeout})
                for upd in res.get("result", []):
                    offset = int(upd["update_id"]) + 1
                    self._dispatch(upd)
            except (urllib.error.URLError, TimeoutError) as exc:
                logger.warning("Polling error: %s", exc)
                time.sleep(2)

    def _dispatch(self, upd: dict[str, Any]) -> None:
        if "message" in upd and "text" in upd["message"]:
            msg = upd["message"]
            resp = self.router.handle_message(int(msg["from"]["id"]), str(msg["text"]))
            self.send_response(int(msg["chat"]["id"]), resp)
        elif "callback_query" in upd:
            cb = upd["callback_query"]
            chat_id = int(cb["message"]["chat"]["id"])
            resp = self.router.handle_callback(int(cb["from"]["id"]), str(cb.get("data", "")))
            self._call("answerCallbackQuery", {"callback_query_id": cb["id"]})
            self.send_response(chat_id, resp)
