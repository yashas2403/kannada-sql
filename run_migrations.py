#!/usr/bin/env python3
"""
Run all pending SQL migrations in order.
Usage:  python run_migrations.py
        python run_migrations.py --dry-run
"""

import argparse
import sys
from pathlib import Path

import psycopg2

# Add project root to path
sys.path.insert(0, str(Path(__file__).parent))
from config import Config


MIGRATIONS_DIR = Path(__file__).parent / "migrations"

# Track applied migrations in Postgres itself
CREATE_TRACKING_TABLE = """
CREATE TABLE IF NOT EXISTS _migrations (
    id          SERIAL PRIMARY KEY,
    filename    TEXT NOT NULL UNIQUE,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""


def get_applied(conn) -> set[str]:
    with conn.cursor() as cur:
        cur.execute("SELECT filename FROM _migrations")
        return {row[0] for row in cur.fetchall()}


def apply(conn, path: Path, dry_run: bool) -> None:
    sql = path.read_text(encoding="utf-8")
    if dry_run:
        print(f"  [DRY RUN] Would apply: {path.name}")
        return
    with conn.cursor() as cur:
        cur.execute(sql)
        cur.execute("INSERT INTO _migrations (filename) VALUES (%s)", (path.name,))
    conn.commit()
    print(f"  ✅ Applied: {path.name}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    Config.validate()
    conn = psycopg2.connect(Config.get_dsn())

    with conn.cursor() as cur:
        cur.execute(CREATE_TRACKING_TABLE)
    conn.commit()

    applied  = get_applied(conn)
    pending  = sorted(
        p for p in MIGRATIONS_DIR.glob("*.sql")
        if p.name not in applied
    )

    if not pending:
        print("✅ All migrations already applied.")
        conn.close()
        return

    print(f"Applying {len(pending)} migration(s)…")
    for path in pending:
        apply(conn, path, args.dry_run)

    conn.close()
    print("Done.")


if __name__ == "__main__":
    main()
