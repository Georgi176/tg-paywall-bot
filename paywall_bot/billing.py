from __future__ import annotations

import hashlib
import hmac
import sqlite3
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator


@dataclass(frozen=True)
class Plan:
    code: str
    title: str
    days: int
    price_cents: int


@dataclass(frozen=True)
class Invoice:
    invoice_id: str
    user_id: int
    plan_code: str
    amount_cents: int
    status: str  # pending, paid
    referrer_id: int | None


@dataclass(frozen=True)
class Subscription:
    user_id: int
    plan_code: str
    expires_at_iso: str
    is_active: bool


def sign_webhook_payload(secret: str, raw_body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()


def verify_webhook_signature(secret: str, raw_body: bytes, signature_hex: str) -> bool:
    expected = sign_webhook_payload(secret, raw_body)
    return hmac.compare_digest(expected, signature_hex.strip().lower())


class PaywallDatabase:
    """SQLite billing, idempotent webhook processing, subscription stacking & referrals."""

    def __init__(self, db_path: str | Path = "paywall.db", referral_bonus_days: int = 7) -> None:
        self.db_path = str(db_path)
        self.referral_bonus_days = referral_bonus_days
        self._persistent_conn: sqlite3.Connection | None = None
        if self.db_path == ":memory:":
            self._persistent_conn = sqlite3.connect(":memory:")
            self._persistent_conn.row_factory = sqlite3.Row
            self._persistent_conn.execute("PRAGMA foreign_keys = ON")
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        if self._persistent_conn is not None:
            try:
                yield self._persistent_conn
                self._persistent_conn.commit()
            except Exception:
                self._persistent_conn.rollback()
                raise
            return

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS plans (
                    code TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    days INTEGER NOT NULL CHECK (days > 0),
                    price_cents INTEGER NOT NULL CHECK (price_cents > 0)
                );

                CREATE TABLE IF NOT EXISTS referrals (
                    user_id INTEGER PRIMARY KEY,
                    referrer_id INTEGER NOT NULL,
                    rewarded INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS invoices (
                    invoice_id TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL,
                    plan_code TEXT NOT NULL REFERENCES plans(code),
                    amount_cents INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    referrer_id INTEGER
                );

                CREATE TABLE IF NOT EXISTS subscriptions (
                    user_id INTEGER PRIMARY KEY,
                    plan_code TEXT NOT NULL,
                    expires_at_iso TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS processed_webhooks (
                    event_id TEXT PRIMARY KEY,
                    invoice_id TEXT NOT NULL,
                    processed_at TEXT NOT NULL
                );
                """
            )

    def upsert_plan(self, code: str, title: str, days: int, price_cents: int) -> Plan:
        norm = code.strip().lower()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO plans (code, title, days, price_cents)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(code) DO UPDATE SET
                    title = excluded.title,
                    days = excluded.days,
                    price_cents = excluded.price_cents
                """,
                (norm, title.strip(), days, price_cents),
            )
        return Plan(norm, title.strip(), days, price_cents)

    def list_plans(self) -> list[Plan]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM plans ORDER BY price_cents").fetchall()
            return [
                Plan(str(r["code"]), str(r["title"]), int(r["days"]), int(r["price_cents"]))
                for r in rows
            ]

    def get_plan(self, code: str) -> Plan | None:
        with self.connect() as conn:
            r = conn.execute("SELECT * FROM plans WHERE code = ?", (code.strip().lower(),)).fetchone()
            return Plan(str(r["code"]), str(r["title"]), int(r["days"]), int(r["price_cents"])) if r else None

    def bind_referral(self, user_id: int, referrer_id: int) -> bool:
        if user_id == referrer_id:
            return False
        with self.connect() as conn:
            existing = conn.execute("SELECT user_id FROM referrals WHERE user_id = ?", (user_id,)).fetchone()
            if existing:
                return False
            conn.execute(
                "INSERT INTO referrals (user_id, referrer_id, rewarded) VALUES (?, ?, 0)",
                (user_id, referrer_id),
            )
            return True

    def create_invoice(self, user_id: int, plan_code: str) -> Invoice:
        plan = self.get_plan(plan_code)
        if not plan:
            raise ValueError(f"Unknown plan: {plan_code}")
        inv_id = f"inv_{uuid.uuid4().hex[:12]}"
        with self.connect() as conn:
            ref_row = conn.execute(
                "SELECT referrer_id FROM referrals WHERE user_id = ?", (user_id,)
            ).fetchone()
            referrer_id = int(ref_row["referrer_id"]) if ref_row else None
            conn.execute(
                """
                INSERT INTO invoices (invoice_id, user_id, plan_code, amount_cents, status, referrer_id)
                VALUES (?, ?, ?, ?, 'pending', ?)
                """,
                (inv_id, user_id, plan.code, plan.price_cents, referrer_id),
            )
        return Invoice(inv_id, user_id, plan.code, plan.price_cents, "pending", referrer_id)

    def process_payment_webhook(
        self, event_id: str, invoice_id: str, now: datetime | None = None
    ) -> tuple[bool, Subscription]:
        """Idempotently confirm payment, extend subscription & credit first-time referrer."""
        current_now = now or datetime.now(timezone.utc)
        with self.connect() as conn:
            dup = conn.execute(
                "SELECT event_id FROM processed_webhooks WHERE event_id = ?", (event_id,)
            ).fetchone()
            inv = conn.execute(
                "SELECT * FROM invoices WHERE invoice_id = ?", (invoice_id,)
            ).fetchone()
            if not inv:
                raise ValueError(f"Invoice not found: {invoice_id}")

            user_id = int(inv["user_id"])
            plan_code = str(inv["plan_code"])

            if dup:
                sub = self._get_sub_in_tx(conn, user_id)
                if not sub:
                    raise RuntimeError("Webhook marked processed but subscription missing")
                return False, sub

            plan = conn.execute("SELECT * FROM plans WHERE code = ?", (plan_code,)).fetchone()
            days = int(plan["days"])

            conn.execute(
                "INSERT INTO processed_webhooks (event_id, invoice_id, processed_at) VALUES (?, ?, ?)",
                (event_id, invoice_id, current_now.isoformat()),
            )
            conn.execute("UPDATE invoices SET status = 'paid' WHERE invoice_id = ?", (invoice_id,))

            sub = self._extend_user_days_in_tx(conn, user_id, plan_code, days, current_now)

            # First paid invoice rewards referrer with bonus days
            ref_row = conn.execute(
                "SELECT referrer_id, rewarded FROM referrals WHERE user_id = ?", (user_id,)
            ).fetchone()
            if ref_row and int(ref_row["rewarded"]) == 0:
                referrer_id = int(ref_row["referrer_id"])
                self._extend_user_days_in_tx(
                    conn, referrer_id, "referral_bonus", self.referral_bonus_days, current_now
                )
                conn.execute("UPDATE referrals SET rewarded = 1 WHERE user_id = ?", (user_id,))

            return True, sub

    def get_subscription(self, user_id: int) -> Subscription | None:
        with self.connect() as conn:
            return self._get_sub_in_tx(conn, user_id)

    def expire_overdue_subscriptions(self, now: datetime | None = None) -> list[int]:
        """Deactivate expired subscriptions and return user_ids to remove from private channel."""
        current_now = now or datetime.now(timezone.utc)
        expired_users: list[int] = []
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT user_id, expires_at_iso FROM subscriptions WHERE is_active = 1"
            ).fetchall()
            for r in rows:
                exp = datetime.fromisoformat(str(r["expires_at_iso"]))
                if exp <= current_now:
                    uid = int(r["user_id"])
                    expired_users.append(uid)
                    conn.execute(
                        "UPDATE subscriptions SET is_active = 0 WHERE user_id = ?", (uid,)
                    )
        return expired_users

    def get_mrr_stats(self) -> dict[str, int]:
        with self.connect() as conn:
            active = int(
                conn.execute("SELECT COUNT(*) AS c FROM subscriptions WHERE is_active = 1").fetchone()["c"]
            )
            rev = int(
                conn.execute(
                    "SELECT COALESCE(SUM(amount_cents), 0) AS r FROM invoices WHERE status = 'paid'"
                ).fetchone()["r"]
            )
            return {"active_subscribers": active, "total_revenue_cents": rev}

    @staticmethod
    def _get_sub_in_tx(conn: sqlite3.Connection, user_id: int) -> Subscription | None:
        r = conn.execute("SELECT * FROM subscriptions WHERE user_id = ?", (user_id,)).fetchone()
        if not r:
            return None
        return Subscription(
            user_id=int(r["user_id"]),
            plan_code=str(r["plan_code"]),
            expires_at_iso=str(r["expires_at_iso"]),
            is_active=bool(r["is_active"]),
        )

    @classmethod
    def _extend_user_days_in_tx(
        cls,
        conn: sqlite3.Connection,
        user_id: int,
        plan_code: str,
        add_days: int,
        now: datetime,
    ) -> Subscription:
        existing = cls._get_sub_in_tx(conn, user_id)
        base = now
        if existing and existing.is_active:
            prev_exp = datetime.fromisoformat(existing.expires_at_iso)
            if prev_exp > now:
                base = prev_exp
        new_exp = (base + timedelta(days=add_days)).isoformat()
        conn.execute(
            """
            INSERT INTO subscriptions (user_id, plan_code, expires_at_iso, is_active)
            VALUES (?, ?, ?, 1)
            ON CONFLICT(user_id) DO UPDATE SET
                plan_code = excluded.plan_code,
                expires_at_iso = excluded.expires_at_iso,
                is_active = 1
            """,
            (user_id, plan_code, new_exp),
        )
        return Subscription(user_id=user_id, plan_code=plan_code, expires_at_iso=new_exp, is_active=True)
