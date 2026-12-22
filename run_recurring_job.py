"""Scheduled daily job runner for Q-07 due recurring payments (FR-07, NFR-06).

Runs queries/q07_due_recurring_payments.sql inside a committed transaction so
all due recurring expenses, account balance deductions, and next_date advances
succeed or roll back atomically.

Example daily cron schedule (runs at midnight):
    0 0 * * * /path/to/.venv/bin/python /path/to/run_recurring_job.py
"""
import argparse
from decimal import Decimal

import psycopg2.extras

from db import get_connection, read_query


def process_due_payments(dry_run=False, catch_up=False, max_passes=366):
    """Execute Q-07 due recurring payments and return a summary dictionary."""
    sql = read_query("q07_due_recurring_payments")
    conn = get_connection()
    try:
        if dry_run:
            with conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            ) as cur:
                cur.execute(sql)
                row = cur.fetchone()
            conn.rollback()
            return {
                "passes": 1,
                "processed_payments": int(row["processed_payments"]),
                "updated_accounts": int(row["updated_accounts"]),
                "rescheduled_payments": int(row["rescheduled_payments"]),
                "total_amount": Decimal(row["total_amount"]),
                "dry_run": True,
            }

        totals = {
            "passes": 0,
            "processed_payments": 0,
            "updated_accounts": 0,
            "rescheduled_payments": 0,
            "total_amount": Decimal("0"),
            "dry_run": False,
        }
        max_runs = max_passes if catch_up else 1
        for _ in range(max_runs):
            with conn.cursor(
                cursor_factory=psycopg2.extras.RealDictCursor
            ) as cur:
                cur.execute(sql)
                row = cur.fetchone()
            conn.commit()
            processed = int(row["processed_payments"])
            if catch_up and processed == 0 and totals["passes"] > 0:
                break
            totals["passes"] += 1
            totals["processed_payments"] += processed
            totals["updated_accounts"] += int(row["updated_accounts"])
            totals["rescheduled_payments"] += int(row["rescheduled_payments"])
            totals["total_amount"] += Decimal(row["total_amount"])
            if not catch_up or processed == 0:
                break
        return totals
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def main():
    """CLI entry point for processing due recurring payments."""
    parser = argparse.ArgumentParser(
        description="Process due recurring payments via Q-07."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Execute Q-07 once and roll back without saving changes.",
    )
    parser.add_argument(
        "--catch-up",
        action="store_true",
        help="Repeat atomic passes until no due payments remain.",
    )
    args = parser.parse_args()

    result = process_due_payments(
        dry_run=args.dry_run, catch_up=args.catch_up
    )
    mode = "Dry run" if result["dry_run"] else "Committed"
    print(
        f"{mode}: processed {result['processed_payments']} payment(s) "
        f"totaling {result['total_amount']:.2f} across "
        f"{result['updated_accounts']} account(s) "
        f"({result['passes']} pass(es))."
    )


if __name__ == "__main__":
    main()
