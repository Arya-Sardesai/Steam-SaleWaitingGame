"""Sending email. Uses Brevo's HTTP API (free tier: 300 emails/day).

Hugging Face Spaces block normal mail ports, so this goes over HTTPS instead of SMTP.

    BREVO_API_KEY       from Brevo: SMTP & API -> API keys
    ALERTS_FROM_EMAIL   a sender address you've verified in Brevo (Senders, domains & IPs)
    ALERTS_FROM_NAME    shown as the sender (default "Sale Waiting Game")

With no BREVO_API_KEY set, emails are printed to the log instead of sent (local runs and tests).
"""
from __future__ import annotations

import os


class ConsoleMailer:
    def __init__(self):
        self.outbox: list[dict] = []

    def send(self, to: str, subject: str, html: str, text: str) -> None:
        self.outbox.append({"to": to, "subject": subject, "html": html, "text": text})
        print(f"[email not sent: no BREVO_API_KEY] to={to} subject={subject!r}\n{text}\n")


class BrevoMailer:
    URL = "https://api.brevo.com/v3/smtp/email"

    def __init__(self, api_key: str, sender_email: str, sender_name: str):
        import httpx
        self.client = httpx.Client(timeout=20)
        self.api_key, self.sender = api_key, {"email": sender_email, "name": sender_name}

    def send(self, to: str, subject: str, html: str, text: str) -> None:
        r = self.client.post(self.URL, headers={"api-key": self.api_key, "accept": "application/json"}, json={
            "sender": self.sender, "to": [{"email": to}], "subject": subject,
            "htmlContent": html, "textContent": text,
        })
        if r.status_code >= 300:
            raise RuntimeError(f"Brevo {r.status_code}: {r.text[:300]}")


_mailer = None


def get_mailer():
    global _mailer
    if _mailer is None:
        key = os.getenv("BREVO_API_KEY")
        sender = os.getenv("ALERTS_FROM_EMAIL")
        if key and sender:
            _mailer = BrevoMailer(key, sender, os.getenv("ALERTS_FROM_NAME", "Sale Waiting Game"))
        else:
            _mailer = ConsoleMailer()
    return _mailer


def set_mailer(m) -> None:
    """For tests."""
    global _mailer
    _mailer = m
