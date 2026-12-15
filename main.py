from __future__ import annotations

import argparse
import json
import logging
import os
import threading

from paywall_bot.billing import PaywallDatabase, sign_webhook_payload
from paywall_bot.router import PaywallBotRouter
from paywall_bot.telegram_api import TelegramPaywallClient
from paywall_bot.webhook_server import make_webhook_server, process_signed_webhook_request


def seed_plans(db: PaywallDatabase) -> None:
    db.upsert_plan("monthly", "VIP Доступ — 30 дней", 30, 1500)
    db.upsert_plan("quarter", "VIP Доступ — 90 дней (-20%)", 90, 3600)
    db.upsert_plan("annual", "VIP Клуб — 365 дней", 365, 11900)


def run_demo(db: PaywallDatabase, router: PaywallBotRouter, secret: str) -> None:
    print("--- DEMO: Telegram Paid Channel Subscription & Webhook Billing ---")
    print("\n[1] User #202 enters via referral link of User #101:")
    print(router.handle_message(202, "/start ref_101").text)

    inv = db.create_invoice(202, "monthly")
    print(f"\n[2] Created Invoice: {inv.invoice_id} (${inv.amount_cents / 100:.2f})")

    raw_webhook = json.dumps({"event_id": "evt_demo_001", "invoice_id": inv.invoice_id}).encode("utf-8")
    sig = sign_webhook_payload(secret, raw_webhook)
    status, resp = process_signed_webhook_request(db, secret, raw_webhook, sig)
    print(f"\n[3] Signed HMAC-SHA256 Webhook processed (HTTP {status}):\n{json.dumps(resp, indent=2)}")

    print("\n[4] Subscriber #202 /status:")
    print(router.handle_message(202, "/status").text)

    print("\n[5] Referrer #101 automatically received +7 bonus days:")
    print(router.handle_message(101, "/status").text)

    print("\n[6] Admin /revenue:")
    print(router.handle_message(1, "/revenue").text)


def main() -> int:
    parser = argparse.ArgumentParser(description="Telegram Paid Channel Subscription & Webhook Billing Bot")
    parser.add_argument("--db", default=os.getenv("PAYWALL_DB_PATH", "paywall.db"))
    parser.add_argument("--webhook-port", type=int, default=int(os.getenv("WEBHOOK_PORT", "8080")))
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    secret = os.getenv("WEBHOOK_SECRET", "demo_hmac_secret_change_me")
    admin_env = os.getenv("ADMIN_IDS", "1")
    admin_ids = {int(x.strip()) for x in admin_env.split(",") if x.strip().isdigit()}

    db = PaywallDatabase(args.db)
    if args.seed or args.demo:
        seed_plans(db)

    router = PaywallBotRouter(db, bot_username=os.getenv("BOT_USERNAME", "vip_club_bot"), admin_ids=admin_ids)
    if args.demo:
        run_demo(db, router, secret)
        return 0

    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        print("Error: set BOT_TOKEN environment variable (or run with --demo).")
        return 1

    httpd = make_webhook_server("0.0.0.0", args.webhook_port, db, secret)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    logging.info("HMAC Payment Webhook server listening on 0.0.0.0:%d/webhook/payment", args.webhook_port)

    client = TelegramPaywallClient(token=token, router=router, channel_id=os.getenv("CHANNEL_ID", ""))
    client.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
