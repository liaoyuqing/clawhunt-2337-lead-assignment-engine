from __future__ import annotations

import os
from pathlib import Path

import pytest
import redis as redis_lib
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.iam import InMemoryIamDirectory

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required (PostgreSQL 16 test database)")
    return url


@pytest.fixture(scope="session")
def redis_url() -> str:
    url = os.environ.get("TEST_REDIS_URL")
    if not url:
        pytest.skip("TEST_REDIS_URL is required (disposable Redis database)")
    return url


@pytest.fixture(scope="session")
def engine(database_url):
    engine = create_engine(
        database_url, pool_pre_ping=True, pool_size=10, max_overflow=30, future=True
    )
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    os.environ["DATABASE_URL"] = database_url
    from alembic import command
    from alembic.config import Config

    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    command.upgrade(config, "head")
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@pytest.fixture
def db(session_factory):
    with session_factory() as session:
        yield session


@pytest.fixture(autouse=True)
def clean_state(session_factory, redis_url):
    with session_factory() as session:
        session.execute(text("TRUNCATE lead_ownership_logs, leads, sales_assignment_rules CASCADE"))
        session.commit()
    client = redis_lib.Redis.from_url(redis_url)
    for key in client.scan_iter(match="sales:assignment:*"):
        client.delete(key)
    yield


@pytest.fixture
def redis_client(redis_url):
    return redis_lib.Redis.from_url(redis_url)


@pytest.fixture
def iam():
    return InMemoryIamDirectory(default_max_holding=100)


@pytest.fixture
def settings(database_url, redis_url):
    return Settings(
        database_url=database_url,
        redis_url=redis_url,
        default_timezone="Asia/Shanghai",
        default_max_holding=100,
        lock_ttl_ms=30_000,
        lock_wait_ms=15_000,
        lock_retry_ms=20,
    )

