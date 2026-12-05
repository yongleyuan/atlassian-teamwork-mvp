"""Outbound e-mail for account verification.

If SMTP is configured the message is sent over STARTTLS. Otherwise, in
development/test only, the link is written to the log so a local tester can
complete sign-up. In production without SMTP, sending fails loudly.
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage

from app.config import Settings

log = logging.getLogger(__name__)


class MailerNotConfigured(RuntimeError):
    pass


def send_verification_email(settings: Settings, to: str, link: str) -> None:
    if not settings.smtp_host:
        if settings.is_production:
            raise MailerNotConfigured("SMTP_HOST is required to send verification e-mails in production")
        log.warning("DEV MODE (no SMTP configured): e-mail verification link for %s -> %s", to, link)
        return
    msg = EmailMessage()
    msg["Subject"] = "Verify your Teamwork Graph Lite account"
    msg["From"] = settings.smtp_from or settings.smtp_user
    msg["To"] = to
    msg.set_content(
        "Welcome to Teamwork Graph Lite.\n\n"
        f"Confirm your e-mail address by opening this link within 24 hours:\n{link}\n\n"
        "If you did not create an account you can ignore this message."
    )
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
        smtp.starttls()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)
