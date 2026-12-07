"""Runtime settings. Every value comes from environment variables only."""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_TIMEZONE = "Asia/Shanghai"


@dataclass(frozen=True)
class Settings:
    database_url: str
    redis_url: str
    default_timezone: str = DEFAULT_TIMEZONE
    default_max_holding: int = 20
    lock_ttl_ms: int = 30_000
    lock_wait_ms: int = 10_000
    lock_retry_ms: int = 50

    @classmethod
    def from_env(cls) -> "Settings":
        database_url = (os.environ.get("DATABASE_URL") or "").strip()
        redis_url = (os.environ.get("REDIS_URL") or "").strip()
        if not database_url:
            raise RuntimeError("DATABASE_URL is required (postgresql+psycopg://...)")
        if not redis_url:
            raise RuntimeError("REDIS_URL is required (redis://...)")
        return cls(
            database_url=database_url,
            redis_url=redis_url,
            default_timezone=os.environ.get("ASSIGNMENT_TIMEZONE", DEFAULT_TIMEZONE),
            default_max_holding=int(os.environ.get("LEAD_DEFAULT_MAX_HOLDING", "20")),
            lock_ttl_ms=int(os.environ.get("ASSIGNMENT_LOCK_TTL_MS", "30000")),
            lock_wait_ms=int(os.environ.get("ASSIGNMENT_LOCK_WAIT_MS", "10000")),
        )

