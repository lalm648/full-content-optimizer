"""Redis-backed sliding-window rate limiter + concurrency gate per provider.

Workers across all processes share these gates, so provider RPM limits hold
even with dozens of concurrent Celery workers.
"""
from __future__ import annotations

import time
import uuid

import redis

from app.core.config import settings

_pool = redis.ConnectionPool.from_url(settings.redis_url, max_connections=50)


def _client() -> redis.Redis:
    return redis.Redis(connection_pool=_pool)


class ProviderThrottle:
    def __init__(self, provider_id: str, requests_per_minute: int, concurrent: int):
        self.provider_id = provider_id
        self.rpm = max(1, requests_per_minute)
        self.concurrent = max(1, concurrent)
        self._slot_token: str | None = None

    def acquire(self, timeout: float = 300.0) -> None:
        """Block until both an RPM slot and a concurrency slot are available."""
        r = _client()
        deadline = time.monotonic() + timeout
        rpm_key = f"ai:rpm:{self.provider_id}"
        sem_key = f"ai:sem:{self.provider_id}"

        while time.monotonic() < deadline:
            now = time.time()
            pipe = r.pipeline()
            pipe.zremrangebyscore(rpm_key, 0, now - 60)
            pipe.zcard(rpm_key)
            _, in_window = pipe.execute()

            r.zremrangebyscore(sem_key, 0, now - 600)  # drop stale slots (crashed workers)
            active = r.zcard(sem_key)

            if in_window < self.rpm and active < self.concurrent:
                token = uuid.uuid4().hex
                pipe = r.pipeline()
                pipe.zadd(rpm_key, {token: now})
                pipe.expire(rpm_key, 120)
                pipe.zadd(sem_key, {token: now})
                pipe.expire(sem_key, 900)
                pipe.execute()
                self._slot_token = token
                return
            time.sleep(0.25 if active >= self.concurrent else 60.0 / self.rpm / 2)

        raise TimeoutError(f"could not acquire AI slot for provider {self.provider_id}")

    def release(self) -> None:
        if self._slot_token:
            _client().zrem(f"ai:sem:{self.provider_id}", self._slot_token)
            self._slot_token = None

    def __enter__(self) -> "ProviderThrottle":
        self.acquire()
        return self

    def __exit__(self, *exc) -> None:
        self.release()


def record_rate_limit_backoff(provider_id: str, seconds: float) -> None:
    _client().setex(f"ai:backoff:{provider_id}", int(max(1, seconds)), "1")


def in_backoff(provider_id: str) -> bool:
    return bool(_client().exists(f"ai:backoff:{provider_id}"))
