"""Background thread that drains the queue, one email at a time, at the pace
the throttle allows."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from typing import Callable

from .models import EmailRecord, SendResult
from .service import Mailer
from .throttle import earliest_send_time, local_now, random_gap, start_of_day

log = logging.getLogger(__name__)

# Recheck the queue at least this often (seconds). Changes made in this
# process wake the worker instantly; this catches emails queued by other
# processes (the CLI, or another app using the library).
IDLE_WAIT = 5.0
# Pause between tries while there is no network connection (seconds).
OFFLINE_WAIT = 30.0


class Worker(threading.Thread):
    def __init__(self, mailer: Mailer,
                 on_result: Callable[[EmailRecord, SendResult], None] | None = None):
        super().__init__(name="mailer-worker", daemon=True)
        self.mailer = mailer
        self.on_result = on_result
        self._wake = threading.Event()
        self._stopping = threading.Event()
        mailer.on_change(self._wake.set)

        last = mailer.store.last_sent_at()
        t = mailer.settings.throttle
        self.next_slot: datetime = (last.astimezone() + timedelta(seconds=t.min_gap_seconds)) if last else local_now()

    def stop(self) -> None:
        self._stopping.set()
        self._wake.set()

    def run(self) -> None:
        n = self.mailer.store.recover_interrupted()
        if n:
            log.warning("%s email(s) were interrupted mid-send and marked failed", n)
        while not self._stopping.is_set():
            try:
                wait = self.step()
            except Exception:
                log.exception("Worker step failed")
                wait = 30.0
            self._wake.wait(wait)
            self._wake.clear()

    def step(self) -> float:
        """Send at most one email. Returns seconds to wait before the next step."""
        m = self.mailer
        now = local_now()
        if m.paused:
            m.next_send_at = None
            return IDLE_WAIT
        if m.auth_error:
            # Gmail access expired: hold everything until the user reconnects.
            m.next_send_at = None
            return IDLE_WAIT
        due = m.store.next_due_at()
        if due is None:
            m.next_send_at = None
            return IDLE_WAIT

        sent_today = m.store.count_sent_since(start_of_day(now))
        at = earliest_send_time(max(now, due.astimezone()), self.next_slot, sent_today, m.settings.throttle)
        m.next_send_at = at
        if at > now:
            return min((at - now).total_seconds(), IDLE_WAIT)

        rec = m.store.claim_next_due()
        if rec is None:
            return 1.0
        result = m.send_record(rec)
        if result.ok:
            self.next_slot = local_now() + random_gap(m.settings.throttle)
        elif result.offline:
            self.next_slot = local_now() + timedelta(seconds=OFFLINE_WAIT)
        if self.on_result:
            try:
                self.on_result(rec, result)
            except Exception:
                log.exception("on_result callback failed")
        return 0.5
