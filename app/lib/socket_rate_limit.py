"""Per-user event limits shared by workers when Redis is enabled."""

from __future__ import annotations

from threading import Lock
from time import monotonic
from weakref import WeakSet


class SocketRateLimiter:
    _instances: WeakSet[SocketRateLimiter] = WeakSet()

    @classmethod
    def reset_all(cls) -> None:
        """Forget in-process counts (tests share one app, so limits must not carry over)."""
        for limiter in list(cls._instances):
            with limiter.lock:
                limiter.windows.clear()

    def __init__(self, redis_url: str | None = None) -> None:
        self.windows: dict[str, tuple[float, int]] = {}
        self.lock = Lock()
        SocketRateLimiter._instances.add(self)
        self.redis = None
        if redis_url:
            from redis import Redis

            self.redis = Redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)

    def forget(self, user_id: int | str, event: str) -> None:
        """Start the count again before its time is up."""
        key = f'kettlewright:socket-limit:{user_id}:{event}'
        if self.redis is not None:
            self.redis.delete(key)
            return
        with self.lock:
            self.windows.pop(key, None)

    def allow(self, user_id: int | str, event: str, limit: int, seconds: int) -> bool:
        key = f'kettlewright:socket-limit:{user_id}:{event}'
        if self.redis is not None:
            # Set expiry atomically with the first increment, across all workers.
            count = self.redis.eval(
                '''
                local count = redis.call('INCR', KEYS[1])
                if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
                return count
            ''',
                1,
                key,
                seconds,
            )
            return count <= limit
        now = monotonic()
        with self.lock:
            self.windows = {k: v for k, v in self.windows.items() if v[0] > now}
            expiry, count = self.windows.get(key, (now + seconds, 0))
            self.windows[key] = (expiry, count + 1)
            return count < limit
