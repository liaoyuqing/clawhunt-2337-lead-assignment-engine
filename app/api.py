"""Thin FastAPI surface for the engine (rule configuration API is out of scope)."""
from __future__ import annotations

import json
import os
from datetime import datetime
from functools import lru_cache
from typing import Any
from uuid import UUID

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from redis import Redis

from .config import Settings
from .db import session_scope
from .engine import LeadDeletedError, LeadNotFoundError, assign_lead, dispatch_due_leads
from .iam import InMemoryIamDirectory


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()


@lru_cache(maxsize=1)
def get_iam() -> InMemoryIamDirectory:
    directory = InMemoryIamDirectory(default_max_holding=get_settings().default_max_holding)
    raw = os.environ.get("IAM_DIRECTORY_JSON") or "[]"
    for item in json.loads(raw):
        directory.add(
            UUID(str(item["user_id"])),
            status=item.get("status", "active"),
            max_holding=item.get("max_holding"),
            display_name=item.get("display_name"),
        )
    return directory


@lru_cache(maxsize=1)
def get_redis() -> Redis:
    return Redis.from_url(get_settings().redis_url)


class DispatchRequest(BaseModel):
    now: str | None = None
    limit: int = 500


app = FastAPI(title="Lead Assignment Engine", version="1.0.0")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/internal/assignment/leads/{lead_id}")
def assign_lead_endpoint(lead_id: UUID, now: str | None = None) -> dict[str, Any]:
    moment = datetime.fromisoformat(now) if now else None
    try:
        with session_scope() as session:
            outcome = assign_lead(
                session, lead_id, iam=get_iam(), redis=get_redis(),
                settings=get_settings(), now=moment,
            )
            return outcome.as_dict()
    except LeadNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except LeadDeletedError as exc:
        raise HTTPException(status_code=410, detail=str(exc)) from exc


@app.post("/internal/assignment/dispatch-due")
def dispatch_due_endpoint(body: DispatchRequest | None = None) -> dict[str, Any]:
    payload = body or DispatchRequest()
    moment = datetime.fromisoformat(payload.now) if payload.now else None
    with session_scope() as session:
        outcomes = dispatch_due_leads(
            session, iam=get_iam(), redis=get_redis(), settings=get_settings(),
            now=moment, limit=payload.limit,
        )
        return {"count": len(outcomes), "results": [item.as_dict() for item in outcomes]}

