"""Database helpers: raw SQL through psycopg2 (no ORM)."""
import os
from pathlib import Path

import psycopg2
import psycopg2.extras
from dotenv import load_dotenv

load_dotenv()

QUERY_DIR = Path(__file__).parent / "queries"


def get_connection():
    """Open a new PostgreSQL connection using the .env settings."""
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "localhost"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "commoncents"),
        user=os.getenv("DB_USER", "postgres"),
        password=os.getenv("DB_PASSWORD", ""),
    )


def fetch_all(sql, params=None):
    """Run a SELECT with parametrized values and return a list of dicts."""
    conn = get_connection()
    try:
        with conn.cursor(
            cursor_factory=psycopg2.extras.RealDictCursor
        ) as cur:
            cur.execute(sql, params or {})
            return [dict(row) for row in cur.fetchall()]
    finally:
        conn.close()


def fetch_one(sql, params=None):
    """Run a SELECT and return the first row as a dict (or None)."""
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def execute(sql, params=None):
    """Run one INSERT/UPDATE/DELETE, commit it and return RETURNING rows.

    The statement runs in its own transaction: if it fails, nothing is
    saved (rollback) and the error is raised to the caller.
    """
    conn = get_connection()
    try:
        with conn.cursor(
            cursor_factory=psycopg2.extras.RealDictCursor
        ) as cur:
            cur.execute(sql, params or {})
            rows = []
            if cur.description:  # statement had RETURNING
                rows = [dict(row) for row in cur.fetchall()]
        conn.commit()
        return rows
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def read_query(name):
    """Return the SQL text of a planned query file, queries/<name>.sql."""
    return (QUERY_DIR / f"{name}.sql").read_text(encoding="utf-8")
