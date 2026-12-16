"""Real outbound notification: an email with the PDF report attached.

With SMTP_HOST configured the message is sent over SMTP. Without it the .eml file is written to
out/outbox/ and the result says "written to outbox, NOT sent", so nobody mistakes one for the other.
"""
from __future__ import annotations

import smtplib
import ssl
import time
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Dict, Optional

from .config import Settings


def send_email(settings: Settings, to: str, subject: str, body: str, attachment: Optional[Path] = None,
               run_id: str = "") -> Dict[str, Any]:
    msg = EmailMessage()
    msg["From"] = settings.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg["X-ForensiBot-Run"] = run_id
    msg.set_content(body)
    if attachment and attachment.exists():
        msg.add_attachment(attachment.read_bytes(), maintype="application", subtype="pdf", filename=attachment.name)

    outbox = settings.output_dir / "outbox"
    outbox.mkdir(parents=True, exist_ok=True)
    eml = outbox / ("%s_%d.eml" % (run_id or "mail", int(time.time() * 1000)))
    eml.write_bytes(bytes(msg))   # always keep a copy of what was sent
    if not settings.smtp_host:
        return {"sent": False, "mode": "outbox", "path": str(eml), "to": to,
                "note": "SMTP not configured: written to the outbox, NOT sent."}
    try:
        if settings.smtp_port == 465:
            with smtplib.SMTP_SSL(settings.smtp_host, 465, timeout=20, context=ssl.create_default_context()) as s:
                if settings.smtp_user:
                    s.login(settings.smtp_user, settings.smtp_password)
                s.send_message(msg)
        else:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20) as s:
                try:
                    s.starttls(context=ssl.create_default_context())
                except smtplib.SMTPNotSupportedError:
                    pass
                if settings.smtp_user:
                    s.login(settings.smtp_user, settings.smtp_password)
                s.send_message(msg)
        return {"sent": True, "mode": "smtp", "path": str(eml), "to": to, "note": "Sent via SMTP."}
    except (OSError, smtplib.SMTPException) as exc:
        return {"sent": False, "mode": "smtp_failed", "path": str(eml), "to": to,
                "note": "SMTP failed (%s); the message is in the outbox, NOT sent." % exc}
