"""CLI: python -m app.scheduler dispatch-due [--at ISO8601] [--limit N]."""
from __future__ import annotations

import argparse
import json
import uuid
from datetime import datetime
from zoneinfo import ZoneInfo

from redis import Redis

from .config import Settings
from .db import new_session
from .engine import dispatch_due_leads
from .iam import InMemoryIamDirectory


def build_iam(settings: Settings) -> InMemoryIamDirectory:
    import os

    directory = InMemoryIamDirectory(default_max_holding=settings.default_max_holding)
    for item in json.loads(os.environ.get("IAM_DIRECTORY_JSON") or "[]"):
        directory.add(
            uuid.UUID(str(item["user_id"])),
            status=item.get("status", "active"),
            max_holding=item.get("max_holding"),
            display_name=item.get("display_name"),
        )
    return directory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.scheduler")
    parser.add_argument("command", choices=["dispatch-due"])
    parser.add_argument("--at", help="ISO-8601 timestamp; naive values use ASSIGNMENT_TIMEZONE")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    moment = None
    if args.at:
        moment = datetime.fromisoformat(args.at)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=ZoneInfo(settings.default_timezone))
    redis = Redis.from_url(settings.redis_url)
    session = new_session()
    try:
        outcomes = dispatch_due_leads(
            session, iam=build_iam(settings), redis=redis, settings=settings,
            now=moment, limit=args.limit,
        )
        print(json.dumps([item.as_dict() for item in outcomes], ensure_ascii=False, indent=2))
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
