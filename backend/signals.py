"""Wakes the worker early through Redis. Without Redis it simply looks every second."""

from __future__ import annotations

import threading
from functools import lru_cache

import redis

from backend.config import get_settings

_KEY = "devforce:wake"


@lru_cache
def _client() -> redis.Redis | None:
    url = get_settings().redis_url
    return redis.Redis.from_url(url, socket_timeout=5, socket_connect_timeout=1) if url else None


def wake() -> None:
    client = _client()
    if client:
        try:
            client.lpush(_KEY, 1)
            client.ltrim(_KEY, 0, 3)
        except redis.RedisError:
            pass  # The worker looks again on its own.


def wait_for_work(stopping: threading.Event, seconds: float) -> None:
    client = _client()
    if client:
        try:
            client.brpop([_KEY], timeout=max(1, int(seconds)))
            return
        except redis.RedisError:
            pass
    stopping.wait(seconds)
