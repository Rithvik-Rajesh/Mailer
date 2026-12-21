"""Decides when the next email may go out: a random gap between sends, a
daily cap and an optional send window. Pure functions, easy to test."""
from __future__ import annotations

import random
from datetime import datetime, timedelta

from .config import SendWindow, Throttle


def local_now() -> datetime:
    return datetime.now().astimezone()


def start_of_day(dt: datetime) -> datetime:
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def next_midnight(dt: datetime) -> datetime:
    return start_of_day(dt + timedelta(days=1))


def random_gap(t: Throttle) -> timedelta:
    return timedelta(seconds=random.uniform(t.min_gap_seconds, t.max_gap_seconds))


def align_to_window(t: datetime, w: SendWindow) -> datetime:
    """Move t forward to the first moment inside the send window."""
    if not w.enabled:
        return t
    for _ in range(8):
        opens = t.replace(hour=w.start.hour, minute=w.start.minute, second=0, microsecond=0)
        closes = t.replace(hour=w.end.hour, minute=w.end.minute, second=0, microsecond=0)
        if w.weekdays_only and t.weekday() >= 5:
            t = next_midnight(t)
        elif t < opens:
            return opens
        elif t >= closes:
            t = next_midnight(t)
        else:
            return t
    return t


def earliest_send_time(now: datetime, next_slot: datetime, sent_today: int, t: Throttle) -> datetime:
    """`now` and `next_slot` must be timezone-aware local times."""
    at = max(now, next_slot)
    if sent_today >= t.daily_cap and at.date() == now.date():
        at = next_midnight(now)
    return align_to_window(at, t.send_window)
