"""Thin wrapper over smtplib: one SSL login per batch, CV attached as PDF."""

from __future__ import annotations

import smtplib
from collections.abc import Iterator
from contextlib import contextmanager
from email.message import EmailMessage

from jobpilot.core.config import SmtpSettings
from jobpilot.core.models import EmailDraft


class MailError(Exception):
    """A single message failed; the batch can continue."""


class SmtpSession:
    """Active authenticated SMTP-over-SSL session."""

    def __init__(self, server: smtplib.SMTP_SSL, sender: str) -> None:
        self._server = server
        self._sender = sender

    def send(self, draft: EmailDraft) -> None:
        """Build one email with the CV attached and send it."""
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = draft.to
        message["Subject"] = draft.subject
        message.set_content(draft.body)
        message.add_attachment(  # attach the CV PDF
            draft.attachment.read_bytes(),
            maintype="application",
            subtype="pdf",
            filename=draft.attachment.name,
        )
        try:
            self._server.send_message(message)
        except smtplib.SMTPException as error:
            # Turn the library error into our own type so callers handle one kind of failure.
            raise MailError(str(error)) from error


class Mailer:
    """Opens one SMTP-over-SSL session for a batch of sends."""

    def __init__(self, cfg: SmtpSettings) -> None:
        self._cfg = cfg

    @contextmanager
    def session(self) -> Iterator[SmtpSession]:
        """Log in once, yield a session for sending, and close the connection afterwards."""
        with smtplib.SMTP_SSL(self._cfg.host, self._cfg.port, timeout=30) as server:
            server.login(self._cfg.user, self._cfg.app_password.get_secret_value())
            yield SmtpSession(server, self._cfg.user)
