"""Microsoft Graph mail transport for an Exchange-scoped application identity."""

import base64
import math
import re
import threading
from datetime import UTC, datetime
from email import policy
from email.errors import HeaderParseError
from email.utils import parseaddr, parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

import msal
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.mail.backends.base import BaseEmailBackend
from django.core.mail.message import sanitize_address
from django.core.validators import validate_email

RECIPIENT_DOMAIN_REASON = "Recipient is outside the allowed domains."


class RecipientDomainError(ValueError):
    """The installation refused delivery; this says nothing about mailbox health."""

    def __init__(self):
        super().__init__(RECIPIENT_DOMAIN_REASON)


def check_recipient_domains(recipients, *, address_lists=False):
    """Check mailbox items, or address lists used by MIME recipient headers."""
    if not settings.EMAIL_ALLOWED_DOMAINS:
        return
    for recipient in recipients:
        try:
            if not isinstance(recipient, str) or '\r' in recipient or '\n' in recipient:
                raise ValueError()
            header = policy.default.header_factory('To', recipient)
            if (header.defects or not header.addresses
                    or (not address_lists and len(header.addresses) != 1)
                    or any(group.display_name is not None for group in header.groups)):
                raise ValueError()
            for address in header.addresses:
                validate_email(address.addr_spec)
                if address.domain.lower() not in settings.EMAIL_ALLOWED_DOMAINS:
                    raise ValueError()
        except (ValueError, TypeError, IndexError, HeaderParseError, ValidationError):
            raise RecipientDomainError() from None


def check_message_domains(messages):
    for message in messages:
        check_recipient_domains(message.to + message.cc + message.bcc)
        # Graph derives its envelope from MIME, including Django header overrides.
        for name, value in message.extra_headers.items():
            if name.lower() in {'to', 'cc', 'bcc'}:
                check_recipient_domains([value], address_lists=True)


def mail_subject(subject):
    """Mark outgoing mail only; composed subjects in the delivery log stay intact."""
    return f"[{settings.ENVIRONMENT_LABEL}] {subject}" if settings.ENVIRONMENT_LABEL else subject


def recipient_domain_detail():
    """What a person is told; a labelled installation names itself, so a tester knows which site refuses."""
    from .i18n import translate
    domains = ", ".join(settings.EMAIL_ALLOWED_DOMAINS)
    if settings.ENVIRONMENT_LABEL:
        return translate("{label}: only {domains} email addresses are accepted.",
                         label=settings.ENVIRONMENT_LABEL, domains=domains)
    return translate("Only {domains} email addresses are accepted.", domains=domains)


class GraphMailError(OSError):
    """A delivery failure without credentials, recipient data or message content."""

    def __init__(self, message, *, status_code=None, retry_after=None):
        super().__init__(message)
        self.status_code = status_code
        self.retry_after = retry_after if type(retry_after) is int and 1 <= retry_after <= 86400 else None


def retry_after_seconds(value):
    """Accept delta-seconds or an HTTP date; never retain raw provider headers."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    try:
        if re.fullmatch(r"[0-9]{1,6}", value):
            seconds = int(value)
        else:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                return None
            seconds = math.ceil((date - datetime.now(UTC)).total_seconds())
        return seconds if 1 <= seconds <= 86400 else None
    except (TypeError, ValueError, OverflowError):
        return None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class GraphEmailBackend(BaseEmailBackend):
    def __init__(self, fail_silently=False, *, tenant_id=None, client_id=None, client_secret=None, sender=None, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self._configuration = {"tenant_id": tenant_id, "client_id": client_id, "client_secret": client_secret, "sender": sender}
        self._lock = threading.RLock()
        self._token = None
        self._opener = build_opener(NoRedirect())

    def open(self):
        if self._token:
            return False
        from .runtime_settings import mail_config
        values = self._configuration
        config = mail_config() if any(value is None for value in values.values()) else {}
        for key, value in values.items():
            setattr(self, key, config.get(key, config.get('from_email', '') if key == 'sender' else '') if value is None else value)
        try:
            tenant = str(UUID(self.tenant_id))
            client_id = str(UUID(self.client_id))
            validate_email(self.sender)
            if not self.client_secret:
                raise ValueError()
        except (AttributeError, TypeError, ValueError, ValidationError):
            raise ImproperlyConfigured("Graph mail configuration is incomplete.") from None
        try:
            client = msal.ConfidentialClientApplication(
                client_id,
                authority=f"https://login.microsoftonline.com/{tenant}",
                client_credential=self.client_secret,
                timeout=settings.EMAIL_TIMEOUT,
            )
            result = client.acquire_token_for_client(
                scopes=["https://graph.microsoft.com/.default"]
            )
            self._token = result.get("access_token")
            if not self._token:
                raise GraphMailError("Graph mail authentication failed.")
        except Exception:  # noqa: BLE001 - Do not surface credentials or MSAL response bodies.
            raise GraphMailError("Graph mail authentication failed.") from None
        return True

    def close(self):
        self._token = None

    def send_messages(self, email_messages):
        # Preflight the entire call before even acquiring a Graph token. Policy
        # refusals must reach the caller even when transport errors are silenced.
        if settings.EMAIL_ALLOWED_DOMAINS:
            email_messages = list(email_messages)
            check_message_domains(email_messages)
        if not email_messages:
            return 0
        sent = 0
        with self._lock:
            new_connection = self._token is None
            try:
                self.open()
                for message in email_messages:
                    if not message.recipients():
                        continue
                    if parseaddr(message.from_email)[1].casefold() != self.sender.casefold():
                        raise GraphMailError("Message sender differs from the configured Graph mailbox.")
                    mime = message.message()
                    # SMTP passes Bcc recipients separately; Graph MIME needs them in
                    # the submitted envelope. Exchange removes Bcc on delivery.
                    if message.bcc:
                        mime["Bcc"] = ", ".join(
                            sanitize_address(address, message.encoding or settings.DEFAULT_CHARSET)
                            for address in message.bcc
                        )
                    request = Request(
                        "https://graph.microsoft.com/v1.0/users/"
                        + quote(self.sender, safe="")
                        + "/sendMail",
                        data=base64.b64encode(mime.as_bytes(linesep="\r\n")),
                        headers={
                            "Authorization": "Bearer " + self._token,
                            "Content-Type": "text/plain",
                        },
                        method="POST",
                    )
                    # Never retry a mail POST automatically: a lost response can
                    # already represent an accepted message and an OTP delivery.
                    try:
                        with self._opener.open(request, timeout=settings.EMAIL_TIMEOUT) as response:
                            if response.status != 202:
                                raise GraphMailError("Graph mail was not accepted.")
                    except HTTPError as error:
                        raise GraphMailError(
                            f"Graph mail request failed (HTTP {error.code}).",
                            status_code=error.code,
                            retry_after=retry_after_seconds(error.headers.get("Retry-After")) if error.headers else None,
                        ) from None
                    except (URLError, TimeoutError, OSError):
                        raise GraphMailError("Graph mail transport failed.") from None
                    sent += 1
            except Exception:
                if not self.fail_silently:
                    raise
            finally:
                if new_connection:
                    self.close()
        return sent


class ConfiguredEmailBackend(BaseEmailBackend):
    """Resolve stored transport at send time, including scheduler jobs outside requests."""
    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self._backend = None

    def open(self):
        if self._backend is not None:
            return False
        from django.core.mail import get_connection
        from django.core.mail.backends.smtp import EmailBackend

        from .runtime_settings import mail_config
        config = mail_config()
        if config['server']:
            backend = get_connection(config['backend'], fail_silently=self.fail_silently)
        elif config['provider'] == 'off':
            return False
        elif not config['configured']:
            if self.fail_silently:
                return False
            raise ImproperlyConfigured("Email configuration is incomplete.")
        elif config['provider'] == 'graph':
            backend = GraphEmailBackend(fail_silently=self.fail_silently,
                tenant_id=config['tenant_id'], client_id=config['client_id'],
                client_secret=config['client_secret'], sender=config['from_email'])
        else:
            backend = EmailBackend(fail_silently=self.fail_silently, host=config['host'], port=config['port'],
                username=config.get('username', ''), password=config.get('password', ''),
                use_tls=config['security'] == 'starttls', use_ssl=config['security'] == 'ssl',
                timeout=settings.EMAIL_TIMEOUT)
        try:
            backend.open()
        except Exception:
            backend.close()
            if self.fail_silently:
                return False
            raise
        self._backend = backend
        return True

    def close(self):
        backend, self._backend = self._backend, None
        if backend is not None:
            backend.close()

    def send_messages(self, email_messages):
        if settings.EMAIL_ALLOWED_DOMAINS:
            email_messages = list(email_messages)
            check_message_domains(email_messages)
        if not email_messages:
            return 0
        new_connection = self.open()
        try:
            return self._backend.send_messages(email_messages) if self._backend is not None else 0
        finally:
            if new_connection:
                self.close()
