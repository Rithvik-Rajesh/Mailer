"""Who writes the email. Today: fixed templates. Later: an AI agent that
returns the same EmailContent, so nothing else has to change."""
from __future__ import annotations

from typing import Protocol

from ..models import EmailContent, Recipient


class TemplateError(Exception):
    """The email could not be written (unknown template, bad variable, missing file)."""


class ContentProvider(Protocol):
    def render(self, recipient: Recipient, template: str) -> EmailContent: ...
