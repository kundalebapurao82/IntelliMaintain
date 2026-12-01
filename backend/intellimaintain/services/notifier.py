"""External notification channels: e-mail (SMTP), Telegram bot and generic webhook.

In-app notifications are always delivered over WebSocket. External channels are
optional and configured in `.env`; the webhook can feed a CMMS/ERP to open work orders
automatically (future-scope item in the project proposal).
"""
from __future__ import annotations

import logging
import smtplib
import time
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage

import httpx

from intellimaintain.common.config import Settings

log = logging.getLogger("notifier")
RANK = {"info": 0, "low": 1, "warning": 2, "medium": 2, "high": 3, "critical": 4}


class Notifier:
    def __init__(self, settings: Settings):
        self.s = settings
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="notify")
        self._last_sent: dict[str, float] = {}

    @property
    def channels(self) -> list[str]:
        out = ["in-app"]
        if self.s.notify_email_enabled and self.s.smtp_host:
            out.append("email")
        if self.s.notify_telegram_enabled and self.s.telegram_bot_token:
            out.append("telegram")
        if self.s.notify_webhook_url:
            out.append("webhook")
        return out

    def notify(self, key: str, severity: str, title: str, body: str, payload: dict | None = None) -> None:
        if RANK.get(severity, 0) < RANK.get(self.s.notify_min_severity, 4):
            return
        now = time.time()
        if now - self._last_sent.get(key, 0) < 600:   # at most one external message per alert / 10 min
            return
        self._last_sent[key] = now
        self._pool.submit(self._send_all, severity, title, body, payload or {})

    def _send_all(self, severity: str, title: str, body: str, payload: dict) -> None:
        subject = f"[IntelliMaintain][{severity.upper()}] {title}"
        if "email" in self.channels:
            try:
                msg = EmailMessage()
                msg["Subject"], msg["From"] = subject, self.s.smtp_from or self.s.smtp_user
                msg["To"] = self.s.notify_email_to
                msg.set_content(f"{body}\n\n-- {self.s.plant_name}")
                with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=15) as smtp:
                    smtp.starttls()
                    if self.s.smtp_user:
                        smtp.login(self.s.smtp_user, self.s.smtp_password)
                    smtp.send_message(msg)
            except Exception as exc:
                log.warning("email notification failed: %s", exc)
        if "telegram" in self.channels:
            try:
                httpx.post(f"https://api.telegram.org/bot{self.s.telegram_bot_token}/sendMessage",
                           json={"chat_id": self.s.telegram_chat_id, "text": f"{subject}\n\n{body}"}, timeout=15)
            except Exception as exc:
                log.warning("telegram notification failed: %s", exc)
        if "webhook" in self.channels:
            try:
                httpx.post(self.s.notify_webhook_url, json={"severity": severity, "title": title, "text": body,
                                                            "plant": self.s.plant_name, **payload}, timeout=15)
            except Exception as exc:
                log.warning("webhook notification failed: %s", exc)
