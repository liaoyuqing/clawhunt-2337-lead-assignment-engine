"""Regenerate evidence/*.log with real command output (no hand-written numbers).

Usage (PowerShell):
  $env:DATABASE_URL="postgresql+psycopg://..."
  $env:TEST_DATABASE_URL="postgresql+psycopg://..."
  $env:TEST_REDIS_URL="redis://..."
  python scripts/collect_evidence.py

The script resets the public schema of TEST_DATABASE_URL before migrating.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence"
TABLES = ("sales_assignment_rules", "leads", "lead_ownership_logs")


def write(name: str, content: str) -> None:
    EVIDENCE.mkdir(exist_ok=True)
    (EVIDENCE / name).write_text(content, encoding="utf-8")
    print(f"wrote evidence/{name}")


def run(name: str, args: list[str]) -> int:
    env = os.environ.copy()
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    proc = subprocess.run(
        args, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env
    )
    header = "$ " + " ".join(args) + "\n"
    body = (proc.stdout or "") + (proc.stderr or "")
    write(name, header + body + f"\nEXIT={proc.returncode}\n")
    print(f"{name}: EXIT={proc.returncode}")
    return proc.returncode


def reset_schema(database_url: str) -> None:
    engine = create_engine(database_url, future=True)
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    engine.dispose()


def schema_report(database_url: str) -> str:
    engine = create_engine(database_url, future=True)
    lines: list[str] = []
    with engine.connect() as connection:
        lines.append("tables:")
        rows = connection.execute(text(
            "select table_name from information_schema.tables "
            "where table_schema='public' order by table_name"
        )).all()
        lines.extend(f"  {row[0]}" for row in rows)
        lines.append("")
        lines.append("columns:")
        rows = connection.execute(text(
            "select table_name, column_name, data_type, is_nullable "
            "from information_schema.columns where table_schema='public' "
            "and table_name = any(:names) order by table_name, ordinal_position"
        ), {"names": list(TABLES)}).all()
        lines.extend(
            f"  {table}.{column} {data_type} nullable={is_nullable}"
            for table, column, data_type, is_nullable in rows
        )
        lines.append("")
        lines.append("indexes:")
        rows = connection.execute(text(
            "select tablename, indexname from pg_indexes where schemaname='public' "
            "and tablename = any(:names) order by tablename, indexname"
        ), {"names": list(TABLES)}).all()
        lines.extend(f"  {table}: {index}" for table, index in rows)
        lines.append("")
        lines.append("check constraints:")
        rows = connection.execute(text(
            "select conrelid::regclass::text, conname, pg_get_constraintdef(oid) "
            "from pg_constraint where connamespace='public'::regnamespace "
            "and contype='c' order by 1, 2"
        )).all()
        lines.extend(f"  {table}: {name} {definition}" for table, name, definition in rows)
        lines.append("")
        lines.append("alembic_version:")
        rows = connection.execute(text("select version_num from alembic_version")).all()
        lines.extend(f"  {row[0]}" for row in rows)
    engine.dispose()
    return "\n".join(lines) + "\n"


def main() -> int:
    database_url = os.environ.get("DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")
    test_database_url = os.environ.get("TEST_DATABASE_URL")
    if not database_url or not test_database_url:
        print("DATABASE_URL and TEST_DATABASE_URL are required", file=sys.stderr)
        return 2
    if not os.environ.get("TEST_REDIS_URL"):
        print("TEST_REDIS_URL is required", file=sys.stderr)
        return 2
    os.environ.setdefault("DATABASE_URL", database_url)
    reset_schema(test_database_url)
    failures = 0
    failures += run("01-alembic-upgrade.log", [sys.executable, "-m", "alembic", "upgrade", "head"])
    failures += run("01b-alembic-current.log", [sys.executable, "-m", "alembic", "current"])
    write("07-schema.txt", schema_report(test_database_url))
    failures += run(
        "02-ac1-strategies.log",
        [sys.executable, "-m", "pytest", "tests/test_strategies.py", "tests/test_conditions.py", "-v"],
    )
    failures += run(
        "03-ac2-concurrency.log",
        [sys.executable, "-m", "pytest", "tests/test_concurrency.py", "-v"],
    )
    failures += run(
        "04-ac3-public-sea.log",
        [sys.executable, "-m", "pytest", "tests/test_public_sea.py", "-v"],
    )
    failures += run(
        "05-ac4-work-hours.log",
        [sys.executable, "-m", "pytest", "tests/test_work_hours.py", "-v"],
    )
    failures += run("06-full-suite.log", [sys.executable, "-m", "pytest", "-v"])
    print(f"failures={failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
