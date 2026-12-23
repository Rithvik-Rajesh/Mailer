from datetime import datetime, time, timedelta
from email import message_from_bytes

import pytest

from mailer.config import SendWindow, Throttle
from mailer.models import Status
from mailer.parsing import guess_company, guess_name, parse_csv, parse_text
from mailer.throttle import align_to_window, earliest_send_time
from mailer.worker import Worker


# ---- parsing -----------------------------------------------------------------
@pytest.mark.parametrize("email,name,company", [
    ("jane.doe@acme.com", "Jane Doe", "Acme"),
    ("john_smith42@big-corp.co.uk", "John Smith", "Big Corp"),
    ("careers@stripe.com", None, "Stripe"),
    ("priya@gmail.com", "Priya", None),
])
def test_guesses(email, name, company):
    assert guess_name(email) == name
    assert guess_company(email) == company


def test_parse_formats():
    rs = parse_text(
        "Jane Doe <JANE@acme.com>\n"
        "bob@x.io, Bob Stone, Xio Labs\n"
        "a@one.com b@two.com\n"
        "jane@acme.com\n"  # duplicate of line 1
    )
    assert [r.email for r in rs] == ["jane@acme.com", "bob@x.io", "a@one.com", "b@two.com"]
    assert rs[0].name == "Jane Doe" and rs[0].company == "Acme"
    assert rs[1].name == "Bob Stone" and rs[1].company == "Xio Labs"


def test_parse_csv_extra_columns():
    rs = parse_csv("Email,Name,Company,Role\njane@acme.com,Jane,,SWE\nnot-an-email,x,y,z\n")
    assert len(rs) == 1
    assert rs[0].company == "Acme" and rs[0].extra == {"role": "SWE"}


# ---- throttle ----------------------------------------------------------------
def local(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi).astimezone()


def test_window_moves_to_next_weekday_morning():
    w = SendWindow(enabled=True, start=time(9), end=time(19), weekdays_only=True)
    fri_night = local(2026, 12, 18, 22)  # a Friday
    assert align_to_window(fri_night, w) == local(2026, 12, 21, 9)  # Monday 9:00
    assert align_to_window(local(2026, 12, 21, 7), w) == local(2026, 12, 21, 9)
    assert align_to_window(local(2026, 12, 21, 11), w) == local(2026, 12, 21, 11)


def test_daily_cap_pushes_to_tomorrow():
    t = Throttle(daily_cap=2, send_window=SendWindow(enabled=False))
    now = local(2026, 12, 21, 12)
    assert earliest_send_time(now, now, 1, t) == now
    assert earliest_send_time(now, now, 2, t) == local(2026, 12, 22, 0)
    later = now + timedelta(seconds=90)
    assert earliest_send_time(now, later, 0, t) == later


# ---- service -----------------------------------------------------------------
def test_render_fills_template(mailer):
    c = mailer.preview("jane.doe@acme.com", "cold_outreach")
    assert "Hi Jane," in c.body_text
    assert "Acme" in c.subject
    assert [p.name for p in c.attachments] == ["resume.pdf"]


def test_role_mailbox_greeting(mailer):
    assert "Hi there," in mailer.preview("careers@acme.com").body_text


def test_duplicates_blocked_unless_forced(mailer):
    first = mailer.enqueue_text("jane@acme.com")[0]
    assert first.queued
    again = mailer.enqueue_text("JANE@acme.com")[0]
    assert not again.queued and again.duplicate_of.id == first.record.id
    assert mailer.enqueue_text("jane@acme.com", force=True)[0].queued


def test_cancelled_is_not_a_duplicate(mailer):
    rec = mailer.enqueue_text("jane@acme.com")[0].record
    mailer.cancel(rec.id)
    assert mailer.enqueue_text("jane@acme.com")[0].queued


def test_missing_resume_rejected_at_queue_time(mailer, settings):
    settings.attachment_path("resume").unlink()
    r = mailer.enqueue_text("jane@acme.com")[0]
    assert not r.queued and "not found" in r.error


def test_worker_sends_and_respects_gap(mailer, settings):
    settings.throttle.send_window.enabled = False
    mailer.enqueue_text("a@acme.com\nb@acme.com")
    w = Worker(mailer)
    w.step()  # sends the first
    assert mailer.store.count(Status.SENT) == 1
    w.step()  # second must wait for the random gap
    assert mailer.store.count(Status.SENT) == 1
    gap = (mailer.next_send_at - datetime.now().astimezone()).total_seconds()
    assert gap >= settings.throttle.min_gap_seconds - 2

    eml = next((settings.data_path / "outbox").glob("*.eml"))
    msg = message_from_bytes(eml.read_bytes())
    assert "a@acme.com" in msg["To"]
    assert any(p.get_filename() == "resume.pdf" for p in msg.walk())


def test_retryable_failure_requeues(mailer, settings):
    from mailer.models import SendResult

    class Flaky:
        def send(self, msg):
            return SendResult(ok=False, error="Gmail API 503", retryable=True)

    mailer._transport = Flaky()
    settings.throttle.send_window.enabled = False
    rec = mailer.enqueue_text("a@acme.com")[0].record
    Worker(mailer).step()
    rec = mailer.store.get(rec.id)
    assert rec.status == Status.QUEUED and rec.attempts == 1 and rec.last_error


def test_dashboard_api(mailer):
    from fastapi.testclient import TestClient
    from mailer.dashboard.server import create_app

    c = TestClient(create_app(mailer))
    assert c.get("/").status_code == 200
    r = c.post("/api/emails", json={"text": "jane@acme.com, Jane, Acme"}).json()
    assert r[0]["queued"]
    assert c.post("/api/emails", json={"text": "jane@acme.com"}).json()[0]["duplicate_of"]
    rows = c.get("/api/emails?status=queued").json()
    assert len(rows) == 1
    assert "Hi Jane" in c.get(f"/api/emails/{rows[0]['id']}/preview").json()["body"]
    assert c.get("/api/stats").json()["queued"] == 1


def test_expired_gmail_keeps_emails_queued_until_reconnect(mailer, settings):
    from mailer.models import SendResult
    from mailer.transport import DryRunTransport

    class Expired:
        def send(self, msg):
            return SendResult(ok=False, error="Gmail access expired", needs_auth=True)

    settings.throttle.send_window.enabled = False
    mailer._transport = Expired()
    rec = mailer.enqueue_text("a@acme.com")[0].record
    w = Worker(mailer)
    w.step()

    rec = mailer.store.get(rec.id)
    assert rec.status == Status.QUEUED and rec.attempts == 0  # not failed, no attempt used
    assert mailer.auth_error and not mailer.stats().gmail_connected
    w.step()  # holds while disconnected
    assert mailer.store.count(Status.SENT) == 0

    mailer._transport = DryRunTransport(settings.data_path / "outbox")
    mailer.clear_auth_error()  # what reconnecting does
    w.step()
    assert mailer.store.get(rec.id).status == Status.SENT


def _offline_errors():
    import socket

    from google.auth.exceptions import TransportError
    from httplib2 import ServerNotFoundError
    return [ServerNotFoundError("Unable to find the server"), TransportError("Unable to find the server"),
            socket.gaierror(8, "nodename nor servname provided")]


@pytest.mark.parametrize("error", _offline_errors(), ids=lambda e: type(e).__name__)
def test_offline_keeps_emails_queued_and_pauses(mailer, settings, tmp_path, error):
    from unittest.mock import MagicMock

    from mailer.transport import DryRunTransport
    from mailer.transport.gmail_api import GmailTransport

    settings.throttle.send_window.enabled = False
    gmail = GmailTransport(tmp_path / "c.json", tmp_path / "t.json")
    gmail._service = MagicMock()
    execute = gmail._service.users().messages().send().execute
    execute.side_effect = error
    mailer._transport = gmail
    mailer.enqueue_text("a@acme.com\nb@acme.com")
    w = Worker(mailer)
    w.step()
    w.step()  # must not run through the rest of the queue while offline

    assert execute.call_count == 1
    rows = mailer.history()
    assert all(r.status == Status.QUEUED and r.attempts == 0 for r in rows)
    assert not mailer.auth_error

    mailer._transport = DryRunTransport(settings.data_path / "outbox")
    w.next_slot = datetime.now().astimezone()  # the pause is over
    w.step()
    assert mailer.store.count(Status.SENT) == 1


def test_offline_token_refresh_is_not_an_expired_sign_in(tmp_path, monkeypatch):
    """Starting up without a network must not ask the user to reconnect Gmail."""
    import json

    from google.auth.exceptions import TransportError
    from google.oauth2.credentials import Credentials

    from mailer.models import EmailContent, OutgoingEmail
    from mailer.transport.gmail_api import GmailTransport

    token = tmp_path / "token.json"
    token.write_text(json.dumps({"token": "x", "refresh_token": "x", "client_id": "x", "client_secret": "x",
                                 "expiry": "2020-01-01T00:00:00Z"}))

    def refresh(self, request):
        raise TransportError("Unable to find the server")

    monkeypatch.setattr(Credentials, "refresh", refresh)
    result = GmailTransport(tmp_path / "c.json", token).send(OutgoingEmail(
        to_email="a@acme.com", to_name=None, from_name="Me", from_email="me@example.com", reply_to=None,
        content=EmailContent(subject="s", body_text="b")))
    assert result.offline and not result.needs_auth


def test_store_does_not_deadlock_across_threads(tmp_path):
    """The menu, worker and dashboard all use the store at once. Opening a
    connection per query used to deadlock here and freeze the menu bar."""
    import threading
    import time

    from mailer.models import Recipient
    from mailer.store import Store

    store = Store(tmp_path / "t.db")
    end = time.time() + 2
    errors, sent = [], []

    def run(fn):
        try:
            while time.time() < end:
                fn()
        except Exception as e:
            errors.append(e)

    def read():
        store.count(Status.QUEUED)
        store.list(limit=8)

    def write():
        store.insert(Recipient(email="a@acme.com"), "t", None)
        store.mark_sent(store.claim_next_due().id, "m", "s")
        sent.append(1)

    threads = [threading.Thread(target=run, args=(f,), daemon=True) for f in (read, read, read, write)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not any(t.is_alive() for t in threads), "store deadlocked"
    assert not errors
    assert store.count(Status.SENT) == len(sent) > 0
