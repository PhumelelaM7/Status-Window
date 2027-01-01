"""Brevo transactional email over HTTPS.

PythonAnywhere free accounts cannot open SMTP sockets. Outbound
HTTPS to api.brevo.com is allowlisted, so this backend POSTs to
Brevo's /v3/smtp/email endpoint with the api-key header.
"""

import json
import logging
import urllib.error
import urllib.request
from email.utils import parseaddr

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

BREVO_SEND_URL = "https://api.brevo.com/v3/smtp/email"
DEFAULT_TIMEOUT_SECONDS = 15
SENDER_NAME = "Status Window"
USER_AGENT = "StatusWindow/1.0 (+https://statuswindow.pythonanywhere.com)"


def _brevo_api_key():
    """Return the Brevo API key from settings, never from a log line."""

    return (getattr(settings, "BREVO_API_KEY", "") or "").strip()


def _default_from_email():
    """Return DEFAULT_FROM_EMAIL, stripped."""

    return (getattr(settings, "DEFAULT_FROM_EMAIL", "") or "").strip()


def _sender_payload(from_email):
    """Build Brevo's sender object from a From header or DEFAULT_FROM_EMAIL."""

    raw = (from_email or _default_from_email() or "").strip()
    parsed_name, parsed_email = parseaddr(raw)
    address = parsed_email or raw
    name = parsed_name or SENDER_NAME
    return {"name": name, "email": address}


def _recipient_list(addresses):
    """Turn Django address strings into Brevo recipient objects."""

    recipients = []
    for item in addresses or []:
        _name, email = parseaddr(item)
        address = (email or item or "").strip()
        if address:
            recipients.append({"email": address})
    return recipients


def _html_alternative(message):
    """Return the first text/html alternative, or empty string."""

    for content, mimetype in getattr(message, "alternatives", None) or []:
        if mimetype == "text/html":
            return content or ""
    if getattr(message, "content_subtype", "plain") == "html":
        return message.body or ""
    return ""


def _text_body(message):
    """Return the plain-text body. HTML-only messages still send text."""

    if getattr(message, "content_subtype", "plain") == "html":
        return ""
    return message.body or ""


class BrevoEmailBackend(BaseEmailBackend):
    """Send Django email messages through the Brevo HTTP API."""

    def __init__(
        self,
        fail_silently=True,
        timeout=DEFAULT_TIMEOUT_SECONDS,
        api_key=None,
        **kwargs,
    ):
        super().__init__(**kwargs)
        # Default True: a mail outage must not 500 a password-reset page.
        self.fail_silently = bool(fail_silently)
        try:
            self.timeout = int(timeout)
        except (TypeError, ValueError):
            self.timeout = DEFAULT_TIMEOUT_SECONDS
        if self.timeout <= 0:
            self.timeout = DEFAULT_TIMEOUT_SECONDS
        self.api_key = (api_key if api_key is not None else _brevo_api_key()).strip()

    def send_messages(self, email_messages):
        """POST each message to Brevo. Return the number accepted."""

        if not email_messages:
            return 0
        sent = 0
        for message in email_messages:
            if self._send_one(message):
                sent += 1
        return sent

    def _send_one(self, message):
        """Send one EmailMessage. Log failures without secrets."""

        recipients = _recipient_list(getattr(message, "to", None))
        if not recipients:
            return self._fail("Brevo send skipped: message has no recipients.")

        sender = _sender_payload(getattr(message, "from_email", "") or "")
        if not sender.get("email"):
            return self._fail("Brevo send skipped: DEFAULT_FROM_EMAIL is empty.")

        if not self.api_key:
            return self._fail("Brevo send skipped: BREVO_API_KEY is empty.")

        payload = {
            "sender": sender,
            "to": recipients,
            "subject": message.subject or "",
            "textContent": _text_body(message),
        }
        html = _html_alternative(message)
        if html:
            payload["htmlContent"] = html
        cc = _recipient_list(getattr(message, "cc", None))
        if cc:
            payload["cc"] = cc
        bcc = _recipient_list(getattr(message, "bcc", None))
        if bcc:
            payload["bcc"] = bcc
        reply_to = _recipient_list(getattr(message, "reply_to", None))
        if reply_to:
            payload["replyTo"] = reply_to[0]

        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            BREVO_SEND_URL,
            data=body,
            method="POST",
            headers={
                "accept": "application/json",
                "content-type": "application/json",
                "api-key": self.api_key,
                "user-agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                status = getattr(response, "status", None) or response.getcode()
                if status and int(status) >= 400:
                    return self._fail(f"Brevo send failed with HTTP {int(status)}.")
        except urllib.error.HTTPError as exc:
            return self._fail(f"Brevo send failed with HTTP {exc.code}.")
        except urllib.error.URLError:
            return self._fail("Brevo send failed: network error.")
        except TimeoutError:
            return self._fail("Brevo send failed: timed out.")
        except Exception:
            return self._fail("Brevo send failed: unexpected error.")
        return True

    def _fail(self, log_message):
        """Log a failure without secrets. Raise only when fail_silently is False."""

        logger.error(log_message)
        if self.fail_silently:
            return False
        raise RuntimeError(log_message)
