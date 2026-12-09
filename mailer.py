"""Outbound SMTP alerts (Gmail app password friendly).

Credentials come from the environment (.env) and are never logged.
"""

import logging
import os
import re
import smtplib
import ssl
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr

log = logging.getLogger("flightstatus.mailer")

DEFAULT_FROM_NAME = "Travel Planner"


class MailError(Exception):
    """Raised when an alert could not be handed to the SMTP server."""


def _cfg(name, default=""):
    return (os.environ.get(name) or default).strip()


def configured():
    return bool(_cfg("MAIL_HOST") and _cfg("MAIL_USERNAME") and _cfg("MAIL_PASSWORD"))


def port():
    try:
        return int(_cfg("MAIL_PORT", "587") or 587)
    except ValueError:
        return 587


def from_address():
    frm = _cfg("MAIL_FROM") or _cfg("MAIL_USERNAME")
    if not frm:
        return None
    return formataddr((_cfg("MAIL_FROM_NAME", DEFAULT_FROM_NAME), frm))


def default_recipient():
    """Where alerts go when the tracked flight's owner has no address on file."""
    return _cfg("MAIL_TO") or _cfg("MAIL_FROM") or _cfg("MAIL_USERNAME") or None


def _normalize_cc(cc):
    if not cc:
        return []
    addrs = [a.strip() for a in re.split(r"[,\s;]+", str(cc)) if a.strip()]
    out = []
    for a in addrs:
        if "@" in a:
            out.append(a)
    return out


def send(to_addr, subject, text_body, html_body=None, cc=None):
    if not configured():
        raise MailError("SMTP is not configured (MAIL_HOST / MAIL_USERNAME / MAIL_PASSWORD)")
    if not to_addr or "@" not in to_addr:
        raise MailError("no valid recipient address")

    host = _cfg("MAIL_HOST")
    smtp_port = port()
    user = _cfg("MAIL_USERNAME")
    password = re.sub(r"\s+", "", _cfg("MAIL_PASSWORD"))

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = from_address()
    msg["To"] = to_addr
    cc_list = _normalize_cc(cc)
    if cc_list:
        msg["Cc"] = ", ".join(cc_list)
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    if html_body:
        msg.attach(MIMEText(html_body, "html", "utf-8"))

    # Verify the server certificate and use a modern TLS default for both
    # implicit TLS (465) and STARTTLS (587).
    context = ssl.create_default_context()
    try:
        if smtp_port == 465:
            with smtplib.SMTP_SSL(host, smtp_port, timeout=30, context=context) as smtp:
                smtp.login(user, password)
                smtp.send_message(msg)
        else:
            with smtplib.SMTP(host, smtp_port, timeout=30) as smtp:
                smtp.ehlo()
                smtp.starttls(context=context)
                smtp.ehlo()
                smtp.login(user, password)
                smtp.send_message(msg)
    except smtplib.SMTPAuthenticationError as exc:
        # Gmail returns 535 for a bad/expired app password or 2FA turned off.
        raise MailError(
            "SMTP authentication failed (check the 16-char app password and "
            "that 2-Step Verification is enabled)"
        ) from exc
    except (smtplib.SMTPException, OSError) as exc:
        raise MailError(f"SMTP error: {exc}") from exc

    log.info("alert sent to %s: %s", to_addr, subject)
