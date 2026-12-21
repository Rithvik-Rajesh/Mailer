"""Turns whatever you paste into recipients.

Accepted, one recipient per line:
    jane.doe@acme.com
    jane.doe@acme.com, Jane Doe, Acme
    Jane Doe <jane.doe@acme.com>
    Jane Doe <jane.doe@acme.com>, Acme
A line with several bare addresses becomes several recipients.
Missing names and companies are guessed from the address."""
from __future__ import annotations

import csv
import io
import re

from .models import Recipient

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
ANGLE_RE = re.compile(r"^\s*\"?([^\"<]*?)\"?\s*<\s*(" + EMAIL_RE.pattern + r")\s*>\s*(.*)$")

# Mailboxes that are not a person: greet them with "Hi there".
ROLE_MAILBOXES = {
    "info", "hello", "hi", "contact", "hr", "jobs", "job", "careers", "career", "recruiting",
    "recruitment", "recruiter", "talent", "team", "admin", "support", "office", "hiring",
    "people", "apply", "applications", "work", "join", "founders", "founder", "ceo", "mail",
}
# Free email providers: the domain tells us nothing about the company.
FREE_DOMAINS = {
    "gmail", "googlemail", "yahoo", "outlook", "hotmail", "live", "icloud", "me", "mac",
    "proton", "protonmail", "aol", "zoho", "gmx", "yandex", "mail", "rediffmail", "msn",
}


def is_valid_email(email: str) -> bool:
    return EMAIL_RE.fullmatch(email.strip()) is not None


def guess_name(email: str) -> str | None:
    local = email.split("@", 1)[0].split("+", 1)[0]
    if local.lower() in ROLE_MAILBOXES:
        return None
    parts = [p for p in re.split(r"[._-]+", local) if p and not p.isdigit()]
    parts = [re.sub(r"\d+", "", p) for p in parts]
    parts = [p for p in parts if len(p) > 1]
    if not parts or len(parts) > 3:
        return None
    if len(parts) == 1 and len(parts[0]) > 12:  # e.g. "janedoesmith" - can't split reliably
        return None
    return " ".join(p.capitalize() for p in parts)


def guess_company(email: str) -> str | None:
    domain = email.split("@", 1)[1].lower()
    labels = domain.split(".")
    # Take the label before the public suffix: careers.acme.co.uk -> acme
    core = labels[-3] if len(labels) >= 3 and labels[-2] in {"co", "com", "ac", "org", "net"} else labels[-2]
    if core in FREE_DOMAINS:
        return None
    return core.replace("-", " ").title()


def _clean(s: str | None) -> str | None:
    s = (s or "").strip().strip('"').strip()
    return s or None


def make_recipient(email: str, name: str | None = None, company: str | None = None,
                   extra: dict[str, str] | None = None) -> Recipient:
    email = email.strip().lower()
    return Recipient(
        email=email,
        name=_clean(name) or guess_name(email),
        company=_clean(company) or guess_company(email),
        extra=extra or {},
    )


def parse_line(line: str) -> list[Recipient]:
    line = line.strip()
    if not line or line.startswith("#"):
        return []

    if m := ANGLE_RE.match(line):
        name, email, rest = m.groups()
        company = rest.lstrip(",;\t ").split(",")[0] if rest else None
        return [make_recipient(email, name, company)]

    fields = [f.strip() for f in re.split(r"[,\t;]", line)]
    emails = [f for f in fields if is_valid_email(f)]
    others = [f for f in fields if f and not is_valid_email(f)]

    if len(emails) == 1:
        name = others[0] if others else None
        company = others[1] if len(others) > 1 else None
        return [make_recipient(emails[0], name, company)]

    # Several addresses, or addresses buried in other text: one recipient each.
    return [make_recipient(e) for e in dict.fromkeys(EMAIL_RE.findall(line))]


def parse_text(text: str) -> list[Recipient]:
    """Parse pasted text, keeping the first occurrence of each address."""
    seen: dict[str, Recipient] = {}
    for line in text.splitlines():
        for r in parse_line(line):
            seen.setdefault(r.email, r)
    return list(seen.values())


def parse_csv(text: str) -> list[Recipient]:
    """CSV with an `email` column; `name` and `company` optional; any other
    column becomes a template variable."""
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "email" not in [f.strip().lower() for f in reader.fieldnames]:
        raise ValueError("CSV needs a header row with an `email` column")
    seen: dict[str, Recipient] = {}
    for row in reader:
        row = {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}
        email = row.pop("email", "")
        if not is_valid_email(email):
            continue
        name, company = row.pop("name", ""), row.pop("company", "")
        r = make_recipient(email, name, company, {k: v for k, v in row.items() if k and v})
        seen.setdefault(r.email, r)
    return list(seen.values())


def format_line(r: Recipient) -> str:
    """The editable `email, Name, Company` line shown in the menu bar dialog."""
    return ", ".join([r.email, r.name or "", r.company or ""]).rstrip(", ")
