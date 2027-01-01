"""How many changes each signed-in user has been told of (Socket.IO).

A page carries the number it was made at and adds one for each change it hears of. When its connection comes back, or
its tab is shown again, it says the number it has got to: the same as here means it has missed nothing, so it needn't
ask for its content again. The number starts with a mark of this start of the server, so after a restart every page
asks once.

Several workers count together in Redis, so a change that one of them saves counts for the pages of all. A change is
counted once it is saved and before its news goes out, and a page takes its number before it reads anything, so a page
can ask once too often, never once too few.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Iterable
from threading import Lock
from typing import Any

# The news that is counted. socket_notifications.js counts the same.
CHANGES = {
    'roll_history_changed',
    'journal_changed',
    'party_members_changed',
    'party_actors_changed',
    'campaign_content_changed',
}
START = secrets.token_hex(4)  # The same in all the workers that gunicorn --preload forks from this process.
KEY = 'kettlewright:revisions'


class Revisions:
    def __init__(self, redis_url: str | None = None) -> None:
        self.mark = ''
        self.counts: dict[int, int] = {}
        self.lock = Lock()
        self.redis: Any = None
        self.lost = False  # Redis couldn't count a change.
        if redis_url:
            from redis import Redis

            self.redis = Redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)

    def bump(self, user_ids: Iterable[int]) -> None:
        if self.redis is None:
            with self.lock:
                for user_id in user_ids:
                    self.counts[user_id] = self.counts.get(user_id, 0) + 1
            return
        pipe = self.redis.pipeline(transaction=False)
        for user_id in user_ids:
            pipe.hincrby(KEY, user_id, 1)
        try:
            pipe.execute()
        except Exception:
            self.lost = True
            raise

    def current(self, user_id: int) -> str:
        if self.redis is None:
            with self.lock:
                self.mark = self.mark or secrets.token_hex(4)  # A worker's own: it counts only what it saves itself.
                return f'{START}{self.mark}.{self.counts.get(user_id, 0)}'
        if self.lost:  # What wasn't counted, every page has to ask for: from here the numbers have another mark.
            self.redis.hset(KEY, 'mark', secrets.token_hex(4))
            self.lost = False
        mark, count = self.redis.hmget(KEY, 'mark', user_id)
        if mark is None:  # A new Redis, or one that was emptied.
            self.redis.hsetnx(KEY, 'mark', secrets.token_hex(4))
            mark, count = self.redis.hmget(KEY, 'mark', user_id)
        return f'{START}{mark.decode()}.{int(count or 0)}'


_revisions = Revisions()


def configure(redis_url: str | None) -> None:
    global _revisions
    _revisions = Revisions(redis_url)


def bump(user_ids: Iterable[int | None]) -> None:
    """One more change for each of these users."""
    try:
        _revisions.bump([user_id for user_id in user_ids if user_id is not None])
    except Exception:  # The change is saved, and its news goes out all the same.
        logging.exception('Unable to count a change')


def current(user_id: int) -> str:
    """Where this user's pages are, up to now; '' when it can't be known, and they ask."""
    try:
        return _revisions.current(user_id)
    except Exception:
        logging.exception('Unable to read the count of changes')
        return ''
