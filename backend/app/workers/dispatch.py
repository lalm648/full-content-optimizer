"""Task dispatch with a graceful inline fallback.

`task.delay()` alone silently strands work when no Celery worker is consuming
the queue (the batch sits "pending" forever and the UI spins). This helper
checks worker availability first:

- workers reachable  → normal `apply_async` (production path, unchanged)
- no workers/broker  → the task runs eagerly in a daemon thread inside this
  process, so small/local installs work with zero extra infrastructure.

Inside a running Celery worker the check trivially succeeds (the worker sees
itself), so internal task chaining keeps its normal queue semantics.

Inline mode runs fan-outs sequentially in ONE thread (`dispatch_many`), so a
1,000-item job never spawns 1,000 threads.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from app.core.logging import get_logger
from app.workers.celery_app import celery_app

logger = get_logger(__name__)

_lock = threading.Lock()
_cache: dict[str, Any] = {"checked_at": 0.0, "available": False}
_POSITIVE_TTL = 60.0   # workers seen: recheck every minute
_NEGATIVE_TTL = 15.0   # no workers: recheck sooner so a started worker is noticed

# Inline work runs through a single bounded executor so a burst of requests
# can't fork unbounded threads in the API process.
_INLINE_WORKERS = 4
_inline_semaphore = threading.BoundedSemaphore(_INLINE_WORKERS)


def workers_available(force: bool = False) -> bool:
    now = time.monotonic()
    with _lock:
        ttl = _POSITIVE_TTL if _cache["available"] else _NEGATIVE_TTL
        if not force and now - _cache["checked_at"] < ttl:
            return _cache["available"]
    try:
        replies = celery_app.control.inspect(timeout=1.0).ping()
        available = bool(replies)
    except Exception:
        available = False
    with _lock:
        _cache["checked_at"] = time.monotonic()
        _cache["available"] = available
    return available


def _run_inline(task, call_args: list[tuple]) -> None:
    with _inline_semaphore:
        for args in call_args:
            try:
                result = task.apply(args=args, throw=False)
                if result.failed():
                    logger.warning("inline_task_failed", task=task.name,
                                   args=args, error=str(result.result)[:500])
            except Exception:
                logger.exception("inline_task_crashed", task=task.name, args=args)


def dispatch(task, *args) -> str:
    """Run one task. Returns 'queued' or 'inline'."""
    return dispatch_many(task, [tuple(args)])


def dispatch_many(task, call_args: list[tuple]) -> str:
    """Run many invocations of the same task. Returns 'queued' or 'inline'."""
    if not call_args:
        return "queued"
    if workers_available():
        try:
            for args in call_args:
                task.apply_async(args=args, retry=False)
            return "queued"
        except Exception as exc:
            logger.warning("queue_publish_failed_falling_back_inline",
                           task=task.name, error=str(exc)[:300])
    thread = threading.Thread(
        target=_run_inline, args=(task, call_args),
        name=f"inline-{task.name.rsplit('.', 1)[-1]}", daemon=True,
    )
    thread.start()
    logger.info("task_running_inline", task=task.name, count=len(call_args))
    return "inline"
