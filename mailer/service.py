"""MailerService: the one object every interface (menu bar, dashboard, CLI,
or another app/agent importing this package) talks to."""
from __future__ import annotations

import logging
from datetime import timedelta
from typing import Callable

from .config import Settings, load_settings
from .content import ContentProvider, TemplateContentProvider, TemplateError, TemplateInfo
from .models import (EmailContent, EmailRecord, EnqueueResult, OutgoingEmail, Recipient,
                     SendResult, Stats, Status)
from .parsing import is_valid_email, make_recipient, parse_csv, parse_text
from .store import Store, utcnow
from .throttle import local_now, start_of_day
from .transport import DryRunTransport, Transport

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 5


class Mailer:
    def __init__(self, settings: Settings | None = None, transport: Transport | None = None,
                 content: ContentProvider | None = None):
        self.settings = settings or load_settings()
        self.store = Store(self.settings.db_path)
        self.content = content or TemplateContentProvider(self.settings)
        self._transport = transport
        self._listeners: list[Callable[[], None]] = []
        self.next_send_at = None  # set by the worker

    # ---- wiring ----------------------------------------------------------
    @property
    def transport(self) -> Transport:
        if self._transport is None:
            if self.settings.transport == "dry_run":
                self._transport = DryRunTransport(self.settings.data_path / "outbox")
            else:
                from .transport.gmail_api import GmailTransport
                self._transport = GmailTransport(self.settings.credentials_path, self.settings.token_path)
        return self._transport

    def on_change(self, fn: Callable[[], None]) -> None:
        """Called whenever the queue changes (used to wake the worker)."""
        self._listeners.append(fn)

    def _changed(self) -> None:
        for fn in self._listeners:
            fn()

    def connect_gmail(self) -> None:
        """Opens the browser for Google sign-in and saves the token."""
        from .transport.gmail_api import load_credentials
        load_credentials(self.settings.credentials_path, self.settings.token_path, interactive=True)
        if hasattr(self._transport, "reset"):
            self._transport.reset()
        self.clear_auth_error()

    @property
    def auth_error(self) -> str | None:
        """Set when Gmail access is missing or expired; sending waits until cleared."""
        return self.store.get_flag("auth_error") or None

    def clear_auth_error(self) -> None:
        self.store.set_flag("auth_error", "")
        self._changed()

    # ---- templates -------------------------------------------------------
    def templates(self) -> list[TemplateInfo]:
        return self.content.list()

    def preview(self, recipient: Recipient | str, template: str | None = None) -> EmailContent:
        if isinstance(recipient, str):
            recipient = make_recipient(recipient)
        return self.content.render(recipient, template or self.settings.default_template)

    # ---- queueing --------------------------------------------------------
    def check_duplicate(self, email: str) -> EmailRecord | None:
        return self.store.find_active(email.strip().lower())

    def enqueue(self, recipient: Recipient, template: str | None = None,
                campaign: str | None = None, force: bool = False) -> EnqueueResult:
        template = template or self.settings.default_template
        if not is_valid_email(recipient.email):
            return EnqueueResult(recipient=recipient, queued=False, error="Not a valid email address")
        try:
            self.content.render(recipient, template)  # fail now, not at 3am in the worker
        except TemplateError as e:
            return EnqueueResult(recipient=recipient, queued=False, error=str(e))
        if not force and (dup := self.check_duplicate(recipient.email)):
            return EnqueueResult(recipient=recipient, queued=False, duplicate_of=dup)
        record = self.store.insert(recipient, template, campaign)
        log.info("Queued #%s %s (%s)", record.id, record.email, template)
        self._changed()
        return EnqueueResult(recipient=recipient, queued=True, record=record)

    def enqueue_text(self, text: str, template: str | None = None, campaign: str | None = None,
                     force: bool = False) -> list[EnqueueResult]:
        return [self.enqueue(r, template, campaign, force) for r in parse_text(text)]

    def enqueue_csv(self, text: str, template: str | None = None, campaign: str | None = None,
                    force: bool = False) -> list[EnqueueResult]:
        return [self.enqueue(r, template, campaign, force) for r in parse_csv(text)]

    def cancel(self, id: int) -> bool:
        ok = self.store.cancel(id)
        self._changed()
        return ok

    def retry(self, id: int) -> bool:
        ok = self.store.requeue(id)
        self._changed()
        return ok

    @property
    def paused(self) -> bool:
        return self.store.get_flag("paused") == "1"

    def set_paused(self, value: bool) -> None:
        self.store.set_flag("paused", "1" if value else "0")
        self._changed()

    # ---- sending (called by the worker) -----------------------------------
    def send_record(self, rec: EmailRecord) -> SendResult:
        recipient = Recipient(email=rec.email, name=rec.name, company=rec.company, extra=rec.extra)
        try:
            content = self.content.render(recipient, rec.template)
        except TemplateError as e:
            self.store.mark_failed(rec.id, str(e))
            return SendResult(ok=False, error=str(e))

        s = self.settings.sender
        result = self.transport.send(OutgoingEmail(
            to_email=rec.email, to_name=rec.name, from_name=s.name, from_email=s.email,
            reply_to=s.reply_to, content=content,
        ))
        if result.needs_auth:
            self.store.release(rec.id, result.error or "Gmail not connected")
            self.store.set_flag("auth_error", result.error or "Gmail not connected")
            log.warning("Gmail not connected; #%s stays queued: %s", rec.id, result.error)
        elif result.offline:
            self.store.release(rec.id, result.error or "No connection")
            log.warning("Offline; #%s stays queued: %s", rec.id, result.error)
        elif result.ok:
            self.store.mark_sent(rec.id, result.message_id, content.subject)
            log.info("Sent #%s to %s", rec.id, rec.email)
        elif result.retryable and rec.attempts < MAX_ATTEMPTS:
            delay = timedelta(minutes=2 ** rec.attempts)
            self.store.mark_retry(rec.id, result.error or "error", utcnow() + delay)
            log.warning("Retrying #%s in %s: %s", rec.id, delay, result.error)
        else:
            self.store.mark_failed(rec.id, result.error or "error")
            log.error("Failed #%s %s: %s", rec.id, rec.email, result.error)
        return result

    # ---- reporting -------------------------------------------------------
    def history(self, status: Status | None = None, query: str | None = None,
                limit: int = 500) -> list[EmailRecord]:
        return self.store.list(status, query, limit)

    def _connection_error(self) -> str | None:
        if error := self.auth_error:
            return error
        if self.settings.transport == "gmail" and not self.settings.token_path.exists():
            return "Gmail not connected"
        return None

    def stats(self) -> Stats:
        return Stats(
            queued=self.store.count(Status.QUEUED) + self.store.count(Status.SENDING),
            sent_today=self.store.count_sent_since(start_of_day(local_now())),
            daily_cap=self.settings.throttle.daily_cap,
            sent_total=self.store.count(Status.SENT),
            failed=self.store.count(Status.FAILED),
            paused=self.paused,
            gmail_connected=self._connection_error() is None,
            connection_error=self._connection_error(),
            transport=self.settings.transport,
            next_send_at=self.next_send_at,
        )
