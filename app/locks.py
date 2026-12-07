"""Redis distributed lock and the round-robin cursor primitive."""
from __future__ import annotations

import time
import uuid

from redis import Redis

RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1])
else
  return 0
end
"""


class LockTimeout(RuntimeError):
    """Raised when the distributed lock cannot be acquired in time."""


def round_robin_cursor_key(rule_id: uuid.UUID | str) -> str:
    return f"sales:assignment:rr:{rule_id}"


def assignment_lock_key(org_id: uuid.UUID | str, rule_id: uuid.UUID | str) -> str:
    return f"sales:assignment:lock:{org_id}:{rule_id}"


def next_round_robin_slot(client: Redis, rule_id: uuid.UUID | str) -> int:
    """Monotonic cursor; only called while holding the rule lock."""
    return int(client.incr(round_robin_cursor_key(rule_id))) - 1


class RedisDistributedLock:
    def __init__(
        self,
        client: Redis,
        key: str,
        *,
        ttl_ms: int = 30_000,
        wait_ms: int = 10_000,
        retry_ms: int = 50,
    ) -> None:
        self._client = client
        self._key = key
        self._ttl_ms = ttl_ms
        self._wait_ms = wait_ms
        self._retry_ms = retry_ms
        self._token: str | None = None

    def acquire(self) -> None:
        token = uuid.uuid4().hex
        deadline = time.monotonic() + self._wait_ms / 1000
        while True:
            if self._client.set(self._key, token, nx=True, px=self._ttl_ms):
                self._token = token
                return
            if time.monotonic() >= deadline:
                raise LockTimeout(f"could not acquire lock {self._key} within {self._wait_ms} ms")
            time.sleep(self._retry_ms / 1000)

    def release(self) -> None:
        if self._token is None:
            return
        try:
            self._client.eval(RELEASE_SCRIPT, 1, self._key, self._token)
        finally:
            self._token = None

    def __enter__(self) -> "RedisDistributedLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()

