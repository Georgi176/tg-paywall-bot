from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .billing import PaywallDatabase


def fmt_usd(cents: int) -> str:
    return f"${cents / 100:.2f}"


@dataclass
class BotResponse:
    text: str
    inline_keyboard: list[list[dict[str, str]]] = field(default_factory=list)

    def to_reply_markup(self) -> dict[str, Any] | None:
        return {"inline_keyboard": self.inline_keyboard} if self.inline_keyboard else None


class PaywallBotRouter:
    """Telegram paid channel access, subscription status & referral router."""

    def __init__(
        self,
        db: PaywallDatabase,
        bot_username: str = "vip_club_bot",
        admin_ids: set[int] | None = None,
    ) -> None:
        self.db = db
        self.bot_username = bot_username
        self.admin_ids = admin_ids or set()

    def handle_message(self, user_id: int, text: str) -> BotResponse:
        raw = text.strip()
        if raw.startswith("/start"):
            parts = raw.split(maxsplit=1)
            if len(parts) > 1 and parts[1].startswith("ref_"):
                ref_str = parts[1][4:]
                if ref_str.isdigit():
                    self.db.bind_referral(user_id, int(ref_str))
            return self._render_home()

        if raw.startswith("/status"):
            return self._render_status(user_id)

        if raw.startswith("/ref"):
            return self._render_referral(user_id)

        if raw.startswith("/revenue"):
            if user_id not in self.admin_ids:
                return BotResponse("⛔ Команда доступна только владельцу канала.")
            stats = self.db.get_mrr_stats()
            return BotResponse(
                "💎 *Финансовая сводка закрытого клуба*\n"
                f"• Активных подписчиков: {stats['active_subscribers']}\n"
                f"• Суммарная выручка: {fmt_usd(stats['total_revenue_cents'])}"
            )

        return self._render_home()

    def handle_callback(self, user_id: int, data: str) -> BotResponse:
        if data == "home":
            return self._render_home()
        if data == "plans":
            return self._render_plans()
        if data == "status":
            return self._render_status(user_id)
        if data == "ref":
            return self._render_referral(user_id)
        if data.startswith("buy:"):
            plan_code = data.split(":", 1)[1]
            inv = self.db.create_invoice(user_id, plan_code)
            plan = self.db.get_plan(plan_code)
            return BotResponse(
                f"🧾 *Счёт `{inv.invoice_id}` сформирован*\n"
                f"• Тариф: *{plan.title if plan else plan_code}*\n"
                f"• Сумма: *{fmt_usd(inv.amount_cents)}*\n\n"
                "После оплаты платёжный шлюз отправит подписанный HMAC-вебхук, и бот мгновенно выдаст одноразовую ссылку в закрытый канал.",
                inline_keyboard=[[{"text": "⬅️ К тарифам", "callback_data": "plans"}]],
            )
        return self._render_home()

    def _render_home(self) -> BotResponse:
        return BotResponse(
            "🔐 *Закрытый Telegram-клуб (Paywall & Billing)*\n"
            "Автоматическая выдача доступа по подписке, продление и реферальные бонусы:",
            inline_keyboard=[
                [{"text": "💳 Тарифы подписки", "callback_data": "plans"}],
                [
                    {"text": "👤 Моя подписка", "callback_data": "status"},
                    {"text": "🎁 Реферальная ссылка", "callback_data": "ref"},
                ],
            ],
        )

    def _render_plans(self) -> BotResponse:
        plans = self.db.list_plans()
        kb = [
            [
                {
                    "text": f"{p.title} ({p.days} дн.) — {fmt_usd(p.price_cents)}",
                    "callback_data": f"buy:{p.code}",
                }
            ]
            for p in plans
        ]
        kb.append([{"text": "⬅️ Назад", "callback_data": "home"}])
        return BotResponse("💳 *Выберите тариф доступа:*", inline_keyboard=kb)

    def _render_status(self, user_id: int) -> BotResponse:
        sub = self.db.get_subscription(user_id)
        if not sub or not sub.is_active:
            return BotResponse(
                "👤 У вас пока нет активной подписки.",
                inline_keyboard=[[{"text": "💳 Выбрать тариф", "callback_data": "plans"}]],
            )
        return BotResponse(
            "✅ *Подписка активна!*\n"
            f"• Тариф: `{sub.plan_code}`\n"
            f"• Действует до: `{sub.expires_at_iso[:19]} UTC`",
            inline_keyboard=[[{"text": "🔄 Продлить заранее", "callback_data": "plans"}]],
        )

    def _render_referral(self, user_id: int) -> BotResponse:
        link = f"https://t.me/{self.bot_username}?start=ref_{user_id}"
        return BotResponse(
            "🎁 *Партнёрская программа*\n"
            f"Пригласите друга по вашей персональной ссылке и получите *+{self.db.referral_bonus_days} дней* подписки сразу после его первой оплаты:\n\n"
            f"`{link}`",
            inline_keyboard=[[{"text": "⬅️ Главное меню", "callback_data": "home"}]],
        )
