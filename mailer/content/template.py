"""Templates are files in templates/ named <id>.md.j2:

    ---
    title: Cold outreach
    subject: "Interested in {{ company }}"
    attach: [resume]
    ---
    Hi {{ first_name }}, ...

Variables available: email, name, first_name, company, me (your profile
from config.yaml), plus any extra CSV columns."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined, TemplateSyntaxError, UndefinedError

from ..config import Settings
from ..models import EmailContent, Recipient
from .base import TemplateError

SUFFIX = ".md.j2"
FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n(.*)\Z", re.S)


@dataclass
class TemplateInfo:
    id: str
    title: str
    subject: str
    body: str
    attach: list[str] = field(default_factory=list)


class TemplateContentProvider:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.env = Environment(undefined=StrictUndefined, trim_blocks=True,
                               lstrip_blocks=True, keep_trailing_newline=False)

    # Read fresh from disk each time so edits to a template apply immediately.
    def load(self, template_id: str) -> TemplateInfo:
        path = self.settings.templates_path / f"{template_id}{SUFFIX}"
        if not path.exists():
            raise TemplateError(f"No template '{template_id}' (looked for {path})")
        m = FRONT_MATTER.match(path.read_text())
        if not m:
            raise TemplateError(f"{path.name}: must start with a --- header --- block")
        meta = yaml.safe_load(m.group(1)) or {}
        if "subject" not in meta:
            raise TemplateError(f"{path.name}: header needs a `subject:`")
        return TemplateInfo(
            id=template_id,
            title=meta.get("title", template_id),
            subject=str(meta["subject"]),
            body=m.group(2),
            attach=list(meta.get("attach") or []),
        )

    def list(self) -> list[TemplateInfo]:
        out = []
        for p in sorted(self.settings.templates_path.glob(f"*{SUFFIX}")):
            try:
                out.append(self.load(p.name[: -len(SUFFIX)]))
            except TemplateError:
                continue
        return out

    def context(self, r: Recipient) -> dict:
        first = r.name.split()[0] if r.name else "there"
        return {
            **r.extra,
            "email": r.email,
            "name": r.name,
            "first_name": first,
            "company": r.company,
            "me": dict(self.settings.profile),
        }

    def render(self, recipient: Recipient, template: str) -> EmailContent:
        t = self.load(template)
        ctx = self.context(recipient)
        try:
            subject = self.env.from_string(t.subject).render(ctx)
            body = self.env.from_string(t.body).render(ctx)
        except UndefinedError as e:
            raise TemplateError(f"Template '{template}' uses an unknown variable: {e.message}") from e
        except TemplateSyntaxError as e:
            raise TemplateError(f"Template '{template}' line {e.lineno}: {e.message}") from e

        subject = " ".join(subject.split())  # one line, no stray whitespace
        body = re.sub(r"\n{3,}", "\n\n", body).strip() + "\n"

        attachments = []
        for key in t.attach:
            try:
                path = self.settings.attachment_path(key)
            except KeyError as e:
                raise TemplateError(str(e)) from e
            if not path.exists():
                raise TemplateError(f"Attachment '{key}' not found at {path}")
            if path.stat().st_size > 20 * 1024 * 1024:
                raise TemplateError(f"Attachment '{key}' is over 20 MB")
            attachments.append(path)

        return EmailContent(subject=subject, body_text=body, attachments=attachments)
