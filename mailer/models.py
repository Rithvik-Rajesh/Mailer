"""Plain data types shared by every module. These are also the shapes an
agent or another app sees when it calls the mailer as a tool."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, Field


class Status(StrEnum):
    QUEUED = "queued"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


# Statuses that count as "already emailed" for duplicate protection.
ACTIVE_STATUSES = (Status.QUEUED, Status.SENDING, Status.SENT)


class Recipient(BaseModel):
    email: str
    name: str | None = None
    company: str | None = None
    extra: dict[str, str] = Field(default_factory=dict)


class EmailContent(BaseModel):
    subject: str
    body_text: str
    attachments: list[Path] = Field(default_factory=list)


class OutgoingEmail(BaseModel):
    to_email: str
    to_name: str | None
    from_name: str
    from_email: str
    reply_to: str | None
    content: EmailContent


class SendResult(BaseModel):
    ok: bool
    message_id: str | None = None
    error: str | None = None
    retryable: bool = False
    needs_auth: bool = False  # Gmail access missing/expired: wait for reconnect
    offline: bool = False  # never reached the server, so definitely not sent


class EmailRecord(BaseModel):
    id: int
    email: str
    name: str | None
    company: str | None
    template: str
    campaign: str | None
    status: Status
    attempts: int
    subject: str | None
    message_id: str | None
    last_error: str | None
    extra: dict[str, str]
    created_at: datetime
    next_attempt_at: datetime
    sent_at: datetime | None


class EnqueueResult(BaseModel):
    """Outcome of asking to send to one address."""
    recipient: Recipient
    queued: bool
    record: EmailRecord | None = None
    duplicate_of: EmailRecord | None = None
    error: str | None = None


class Stats(BaseModel):
    queued: int
    sent_today: int
    daily_cap: int
    sent_total: int
    failed: int
    paused: bool
    gmail_connected: bool
    connection_error: str | None = None
    transport: str
    next_send_at: datetime | None
