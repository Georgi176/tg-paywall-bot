from __future__ import annotations

import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from .billing import PaywallDatabase, verify_webhook_signature


def process_signed_webhook_request(
    db: PaywallDatabase,
    webhook_secret: str,
    raw_body: bytes,
    signature_header: str,
) -> tuple[int, dict[str, Any]]:
    """Verify HMAC-SHA256 signature and process payment webhook payload."""
    if not signature_header or not verify_webhook_signature(webhook_secret, raw_body, signature_header):
        return HTTPStatus.UNAUTHORIZED, {"ok": False, "error": "invalid_signature"}

    try:
        payload = json.loads(raw_body.decode("utf-8"))
        event_id = str(payload["event_id"])
        invoice_id = str(payload["invoice_id"])
    except (KeyError, ValueError, UnicodeDecodeError):
        return HTTPStatus.BAD_REQUEST, {"ok": False, "error": "malformed_payload"}

    try:
        created, sub = db.process_payment_webhook(event_id=event_id, invoice_id=invoice_id)
    except ValueError as exc:
        return HTTPStatus.NOT_FOUND, {"ok": False, "error": str(exc)}

    return HTTPStatus.OK, {
        "ok": True,
        "newly_processed": created,
        "user_id": sub.user_id,
        "expires_at": sub.expires_at_iso,
    }


def make_webhook_server(
    host: str, port: int, db: PaywallDatabase, webhook_secret: str
) -> HTTPServer:
    class PaymentWebhookHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/webhook/payment":
                self.send_response(HTTPStatus.NOT_FOUND)
                self.end_headers()
                return
            length = int(self.headers.get("Content-Length", "0"))
            raw_body = self.rfile.read(length)
            sig = self.headers.get("X-Webhook-Signature", "")
            status, resp = process_signed_webhook_request(db, webhook_secret, raw_body, sig)
            body = json.dumps(resp).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    return HTTPServer((host, port), PaymentWebhookHandler)
