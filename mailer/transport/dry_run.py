"""Writes each email to data/outbox/*.eml instead of sending it."""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

from ..models import OutgoingEmail, SendResult
from .base import build_mime


class DryRunTransport:
    def __init__(self, outbox: Path):
        self.outbox = outbox
        outbox.mkdir(parents=True, exist_ok=True)

    def send(self, msg: OutgoingEmail) -> SendResult:
        mime = build_mime(msg)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        safe = re.sub(r"[^A-Za-z0-9@._-]", "_", msg.to_email)
        path = self.outbox / f"{stamp}_{safe}.eml"
        path.write_bytes(mime.as_bytes())
        return SendResult(ok=True, message_id=f"dry-run:{path.name}")
