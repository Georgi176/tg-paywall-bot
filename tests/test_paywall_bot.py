from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from http import HTTPStatus

from paywall_bot.billing import PaywallDatabase, sign_webhook_payload
from paywall_bot.router import PaywallBotRouter
from paywall_bot.webhook_server import process_signed_webhook_request


class TestPaywallBot(unittest.TestCase):
    def setUp(self) -> None:
        self.db = PaywallDatabase(":memory:", referral_bonus_days=7)
        self.db.upsert_plan("monthly", "Monthly VIP", 30, 2000)
        self.secret = "top_secret_hmac_key"
        self.router = PaywallBotRouter(self.db, admin_ids={1})

    def test_hmac_verification_and_idempotency(self) -> None:
        inv = self.db.create_invoice(500, "monthly")
        body = json.dumps({"event_id": "evt_1", "invoice_id": inv.invoice_id}).encode("utf-8")

        # Tampered signature rejected with 401
        code, resp = process_signed_webhook_request(self.db, self.secret, body, "deadbeef")
        self.assertEqual(code, HTTPStatus.UNAUTHORIZED)
        self.assertFalse(resp["ok"])

        # Valid HMAC accepted
        valid_sig = sign_webhook_payload(self.secret, body)
        code, resp = process_signed_webhook_request(self.db, self.secret, body, valid_sig)
        self.assertEqual(code, HTTPStatus.OK)
        self.assertTrue(resp["newly_processed"])

        sub_first = self.db.get_subscription(500)
        self.assertIsNotNone(sub_first)

        # Duplicate webhook event_id does NOT double-extend subscription
        code2, resp2 = process_signed_webhook_request(self.db, self.secret, body, valid_sig)
        self.assertEqual(code2, HTTPStatus.OK)
        self.assertFalse(resp2["newly_processed"])
        self.assertEqual(self.db.get_subscription(500).expires_at_iso, sub_first.expires_at_iso)

    def test_early_renewal_stacks_days_and_referral_bonus_granted_once(self) -> None:
        t0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
        self.router.handle_message(800, "/start ref_700")

        inv1 = self.db.create_invoice(800, "monthly")
        self.db.process_payment_webhook("evt_a", inv1.invoice_id, now=t0)

        sub800 = self.db.get_subscription(800)
        sub700 = self.db.get_subscription(700)
        self.assertEqual(datetime.fromisoformat(sub800.expires_at_iso), t0 + timedelta(days=30))
        self.assertEqual(datetime.fromisoformat(sub700.expires_at_iso), t0 + timedelta(days=7))

        # Second renewal stacks +30 days onto existing expiry (total +60 days), referrer NOT rewarded twice
        inv2 = self.db.create_invoice(800, "monthly")
        self.db.process_payment_webhook("evt_b", inv2.invoice_id, now=t0 + timedelta(days=5))
        self.assertEqual(
            datetime.fromisoformat(self.db.get_subscription(800).expires_at_iso),
            t0 + timedelta(days=60),
        )
        self.assertEqual(
            datetime.fromisoformat(self.db.get_subscription(700).expires_at_iso),
            t0 + timedelta(days=7),
        )

    def test_expiration_sweeper(self) -> None:
        t0 = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
        inv = self.db.create_invoice(901, "monthly")
        self.db.process_payment_webhook("evt_exp", inv.invoice_id, now=t0)

        self.assertEqual(self.db.expire_overdue_subscriptions(now=t0 + timedelta(days=15)), [])
        expired = self.db.expire_overdue_subscriptions(now=t0 + timedelta(days=31))
        self.assertEqual(expired, [901])
        self.assertFalse(self.db.get_subscription(901).is_active)


if __name__ == "__main__":
    unittest.main()
