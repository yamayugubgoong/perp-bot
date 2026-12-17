"""Minimal Telegram Bot API client (HTML messages, inline buttons, long polling)."""
import html

import requests

LIMIT = 4000


def esc(s) -> str:
    return html.escape(str(s), quote=False)


class Telegram:
    def __init__(self, token: str):
        self.token = token
        self.s = requests.Session()

    def _api(self, method: str, payload: dict, timeout: int = 40):
        resp = self.s.post(f"https://api.telegram.org/bot{self.token}/{method}", json=payload, timeout=timeout)
        if not resp.ok:
            # never log the URL: it contains the bot token
            print(f"[telegram] {method} error {resp.status_code}: {resp.text[:300]}", flush=True)
            return None
        return resp.json().get("result")

    @staticmethod
    def _markup(buttons):
        """buttons = rows of dicts: {"text", "callback_data"} or {"text", "url"}."""
        return {"inline_keyboard": buttons} if buttons is not None else None

    def send(self, chat_id, text: str, buttons=None, reply_to: int | None = None) -> int | None:
        if len(text) > LIMIT:
            text = text[: LIMIT - 20] + "\n…"
        payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
        if buttons:
            payload["reply_markup"] = self._markup(buttons)
        if reply_to:
            payload["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
        res = self._api("sendMessage", payload)
        return res.get("message_id") if res else None

    def edit_buttons(self, chat_id, message_id: int, buttons) -> None:
        self._api("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id,
                                              "reply_markup": self._markup(buttons or [])})

    def answer_callback(self, callback_id: str, text: str = "") -> None:
        self._api("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})

    def get_updates(self, offset: int, timeout: int = 25) -> list[dict]:
        return self._api("getUpdates", {"offset": offset, "timeout": timeout,
                                        "allowed_updates": ["message", "callback_query"]},
                         timeout=timeout + 10) or []

    def set_commands(self, commands: list[tuple[str, str]]) -> None:
        self._api("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in commands]})
