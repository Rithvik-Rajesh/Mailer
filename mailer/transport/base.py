"""Who sends the email."""
from __future__ import annotations

import mimetypes
from email.message import EmailMessage
from email.utils import formataddr, make_msgid
from typing import Protocol

from ..models import OutgoingEmail, SendResult


class Transport(Protocol):
    def send(self, msg: OutgoingEmail) -> SendResult: ...


def build_mime(msg: OutgoingEmail) -> EmailMessage:
    """One message, one recipient, plain text plus attachments."""
    m = EmailMessage()
    m["From"] = formataddr((msg.from_name, msg.from_email))
    m["To"] = formataddr((msg.to_name or "", msg.to_email))
    m["Subject"] = msg.content.subject
    m["Message-ID"] = make_msgid(domain=msg.from_email.split("@")[-1])
    if msg.reply_to:
        m["Reply-To"] = msg.reply_to
    m.set_content(msg.content.body_text)
    for path in msg.content.attachments:
        ctype, _ = mimetypes.guess_type(path.name)
        maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
        m.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=path.name)
    return m
