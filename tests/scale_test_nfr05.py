"""NFR-05 10x scalability benchmark for CommonCents (Milestone 3).

Benchmarks all 10 core Flask pages and all 10 planned raw SQL queries (Q-01
through Q-10) against a 10x populated PostgreSQL database (typically
DB_NAME=commoncents_scale10), captures EXPLAIN (ANALYZE, BUFFERS) plans for
Q-07 and Q-08, and asserts every max response/query time is under 2000 ms.

Usage:
    DB_NAME=commoncents_scale10 python tests/scale_test_nfr05.py \
        --out-json docs/nfr05.json --out-txt docs/nfr05.txt
"""
import argparse
import json
import os
import re
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import app  # noqa: E402
from db import fetch_one, get_connection, read_query  # noqa: E402

SAMPLE_PASSWORD = "Password123!"
LIMIT_MS = 2000.0
RUNS = 5
CSRF_RE = re.compile(r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"')

TABLES = (
    "Users",
    "Accounts",
    "Categories",
    "Transactions",
    "SharedBudgets",
    "BudgetMembers",
    "SpendingLimits",
    "Contributions",
    "FinancialGoals",
    "RecurringPayments",
)


def extract_csrf(html):
    """Return the hidden CSRF token from an HTML form."""
    match = CSRF_RE.search(html)
    assert match, "Expected csrf_token hidden input in HTML response."
    return match.group(1)


def login_client(identifier):
    """Return an authenticated Flask test client."""
    client = app.test_client()
    get_resp = client.get("/login")
    assert get_resp.status_code == 200
    csrf = extract_csrf(get_resp.get_data(as_text=True))
    post_resp = client.post(
        "/login",
        data={
            "csrf_token": csrf,
            "identifier": identifier,
            "password": SAMPLE_PASSWORD,
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 302, f"Login failed for {identifier}"
    return client


def get_table_counts():
    """Return exact row counts for all 10 tables and enforce 10x floor."""
    counts = {}
    for table in TABLES:
        row = fetch_one(f"SELECT COUNT(*) AS cnt FROM {table}")
        counts[table] = int(row["cnt"])
    assert counts["Users"] >= 500, (
        f"Expected 10x scale Users >= 500, got {counts['Users']}"
    )
    assert counts["Transactions"] >= 40000, (
        f"Expected 10x scale Transactions >= 40000, "
        f"got {counts['Transactions']}"
    )
    return counts


def pick_benchmark_actors():
    """Select an active Budget Manager with rich data and the Admin user."""
    manager = fetch_one(
        "SELECT u.user_id, u.username, bm.budget_id "
        "FROM Users u "
        "JOIN BudgetMembers bm"
        " ON bm.user_id = u.user_id"
        " AND bm.role = 'Budget Manager'"
        " AND bm.is_active "
        "WHERE u.is_active AND u.role = 'User' "
        "AND EXISTS ("
        " SELECT 1 FROM SpendingLimits sl WHERE sl.budget_id = bm.budget_id"
        ") "
        "AND EXISTS ("
        " SELECT 1 FROM Accounts a"
        " JOIN RecurringPayments rp ON rp.account_id = a.account_id"
        " WHERE a.user_id = u.user_id"
        ") "
        "AND EXISTS ("
        " SELECT 1 FROM Accounts a"
        " JOIN Transactions t ON t.account_id = a.account_id"
        " WHERE a.user_id = u.user_id"
        ") "
        "ORDER BY u.user_id, bm.budget_id LIMIT 1"
    )
    assert manager is not None, (
        "Could not find a Budget Manager with limits, recurring payments, "
        "and transactions."
    )
    admin = fetch_one(
        "SELECT user_id, username FROM Users "
        "WHERE role = 'Admin' AND is_active ORDER BY user_id LIMIT 1"
    )
    assert admin is not None, "Could not find an active Admin user."
    return manager, admin


def summarize_ms(timings_ms):
    """Compute min, median, max (rounded to 2 decimals) and NFR-05 pass."""
    min_ms = round(min(timings_ms), 2)
    med_ms = round(statistics.median(timings_ms), 2)
    max_ms = round(max(timings_ms), 2)
    return {
        "min_ms": min_ms,
        "median_ms": med_ms,
        "max_ms": max_ms,
        "passed": max_ms < LIMIT_MS,
    }


def benchmark_pages(manager, admin):
    """Benchmark 10 Flask routes (1 warmup + RUNS timed requests)."""
    user_client = login_client(manager["username"])
    admin_client = login_client(admin["username"])
    budget_id = manager["budget_id"]

    specs = [
        ("GET /budgets/ (Q-01)", user_client, "/budgets/"),
        (
            "GET /budgets/<id>",
            user_client,
            f"/budgets/{budget_id}",
        ),
        (
            "GET /budgets/<id>/limits (Q-10)",
            user_client,
            f"/budgets/{budget_id}/limits",
        ),
        (
            "GET /budgets/<id>/spending-limits (FR-08)",
            user_client,
            f"/budgets/{budget_id}/spending-limits",
        ),
        ("GET /accounts/ (FR-02)", user_client, "/accounts/"),
        ("GET /recurring/ (FR-07)", user_client, "/recurring/"),
        ("GET /transactions", user_client, "/transactions"),
        ("GET /reports (Q-03 + Q-04)", user_client, "/reports"),
        ("GET /categories", user_client, "/categories"),
        ("GET /admin/users (Q-02)", admin_client, "/admin/users"),
        (
            "GET /recurring/admin/job (FR-07 due)",
            admin_client,
            "/recurring/admin/job",
        ),
        ("GET /stats", admin_client, "/stats"),
    ]

    results = []
    for label, client, path in specs:
        warm = client.get(path)
        assert warm.status_code == 200, (
            f"Warmup {label} returned HTTP {warm.status_code}"
        )
        timings = []
        status = None
        for _ in range(RUNS):
            t0 = time.perf_counter()
            resp = client.get(path)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            status = resp.status_code
            assert status == 200, f"{label} returned HTTP {status}"
            timings.append(elapsed_ms)
        stats = summarize_ms(timings)
        results.append(
            {
                "name": label,
                "path": path,
                "status": status,
                **stats,
            }
        )
    return results


def benchmark_queries(manager):
    """Benchmark all 10 raw SQL queries (Q-01..Q-10) via db.get_connection."""
    uid = manager["user_id"]
    bid = manager["budget_id"]

    query_specs = [
        ("Q-01", "q01_my_shared_budgets", {"user_id": uid}, False),
        (
            "Q-02",
            "q02_admin_user_activity",
            {"min_tx": 0, "limit": 20, "offset": 0},
            False,
        ),
        (
            "Q-03",
            "q03_monthly_income_expense",
            {
                "user_id": uid,
                "date_from": "2026-01-01",
                "date_to": "2026-12-31",
            },
            False,
        ),
        (
            "Q-04",
            "q04_spending_by_category",
            {
                "user_id": uid,
                "date_from": "2026-01-01",
                "date_to": "2026-12-31",
            },
            False,
        ),
        ("Q-05", "q05_goal_progress", {"filter_user_id": uid}, False),
        (
            "Q-06",
            "q06_admin_transaction_monitor",
            {
                "date_from": "2026-01-01",
                "date_to": "2026-12-31",
                "filter_user_id": None,
                "category_id": None,
                "min_amount": None,
                "max_amount": None,
                "limit": 20,
                "offset": 0,
            },
            False,
        ),
        ("Q-07", "q07_due_recurring_payments", {}, True),
        ("Q-08", "q08_categories_without_limit", {"budget_id": bid}, False),
        ("Q-09", "q09_contribution_totals", {"budget_id": bid}, False),
        ("Q-10", "q10_budget_vs_limit", {"budget_id": bid}, False),
    ]

    results = []
    conn = get_connection()
    try:
        for code, filename, params, rollback_each in query_specs:
            sql = read_query(filename)
            with conn.cursor() as cur:
                cur.execute(sql, params)
                cur.fetchall()
            if rollback_each:
                conn.rollback()

            timings = []
            row_count = 0
            for _ in range(RUNS):
                t0 = time.perf_counter()
                with conn.cursor() as cur:
                    cur.execute(sql, params)
                    rows = cur.fetchall()
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                row_count = len(rows)
                if rollback_each:
                    conn.rollback()
                timings.append(elapsed_ms)
            if not rollback_each:
                conn.rollback()

            stats = summarize_ms(timings)
            results.append(
                {
                    "code": code,
                    "file": f"queries/{filename}.sql",
                    "rows": row_count,
                    **stats,
                }
            )
    finally:
        conn.close()
    return results


def capture_explain_plans(budget_id):
    """Capture EXPLAIN (ANALYZE, BUFFERS) for Q-08 and rolled-back Q-07."""
    plans = {}
    q08_sql = read_query("q08_categories_without_limit").strip().rstrip(";")
    q07_sql = read_query("q07_due_recurring_payments").strip().rstrip(";")

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"EXPLAIN (ANALYZE, BUFFERS) {q08_sql}",
                {"budget_id": budget_id},
            )
            plans["Q-08"] = "\n".join(r[0] for r in cur.fetchall())
        conn.rollback()

        with conn.cursor() as cur:
            cur.execute(f"EXPLAIN (ANALYZE, BUFFERS) {q07_sql}")
            plans["Q-07"] = "\n".join(r[0] for r in cur.fetchall())
        conn.rollback()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return plans


def format_report(payload):
    """Build a human-readable summary report string."""
    lines = [
        "=== CommonCents NFR-05 10x Scalability Benchmark ===",
        f"Timestamp : {payload['timestamp_utc']}",
        f"Database  : {payload['db_name']}",
        f"Runs/item : {payload['runs']} (+ 1 warmup), "
        f"limit < {LIMIT_MS:.0f} ms",
        f"Actor     : {payload['actor']['username']} "
        f"(user_id={payload['actor']['user_id']}, "
        f"budget_id={payload['actor']['budget_id']})",
        "",
        "--- Table Row Counts ---",
    ]
    for table, count in payload["table_counts"].items():
        lines.append(f"  {table:<20} {count:>10}")

    lines.extend([
        "",
        "--- Flask Pages (app.test_client) ---",
        f"  {'Endpoint':<42} {'HTTP':>4} {'Min':>8} "
        f"{'Med':>8} {'Max':>8}  Status",
        "  " + "-" * 78,
    ])
    for item in payload["pages"]:
        verdict = "PASS" if item["passed"] else "FAIL"
        lines.append(
            f"  {item['name']:<42} {item['status']:>4} "
            f"{item['min_ms']:>7.2f} {item['median_ms']:>7.2f} "
            f"{item['max_ms']:>7.2f}  {verdict}"
        )

    lines.extend([
        "",
        "--- Raw SQL Complex Queries (Q-01 .. Q-10) ---",
        f"  {'Query':<6} {'File':<38} {'Rows':>6} {'Min':>8} "
        f"{'Med':>8} {'Max':>8}  Status",
        "  " + "-" * 84,
    ])
    for item in payload["queries"]:
        verdict = "PASS" if item["passed"] else "FAIL"
        lines.append(
            f"  {item['code']:<6} {item['file']:<38} {item['rows']:>6} "
            f"{item['min_ms']:>7.2f} {item['median_ms']:>7.2f} "
            f"{item['max_ms']:>7.2f}  {verdict}"
        )

    for code, plan in payload["explain_plans"].items():
        lines.extend([
            "",
            f"--- EXPLAIN (ANALYZE, BUFFERS) {code} ---",
            plan,
        ])

    verdict_all = "PASS" if payload["all_passed"] else "FAIL"
    lines.extend([
        "",
        f"Overall NFR-05 Verdict: {verdict_all}",
    ])
    return "\n".join(lines) + "\n"


def parse_args():
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Run NFR-05 10x scalability benchmark."
    )
    parser.add_argument("--out-json", help="Optional path for JSON report.")
    parser.add_argument("--out-txt", help="Optional path for text report.")
    return parser.parse_args()


def main():
    """Run 10x row checks, page/query benchmarks, EXPLAINs, and assertions."""
    args = parse_args()
    table_counts = get_table_counts()
    manager, admin = pick_benchmark_actors()
    pages = benchmark_pages(manager, admin)
    queries = benchmark_queries(manager)
    explain_plans = capture_explain_plans(manager["budget_id"])

    all_passed = all(p["passed"] for p in pages) and all(
        q["passed"] for q in queries
    )
    payload = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "db_name": os.getenv("DB_NAME", "commoncents"),
        "runs": RUNS,
        "limit_ms": LIMIT_MS,
        "actor": {
            "user_id": manager["user_id"],
            "username": manager["username"],
            "budget_id": manager["budget_id"],
        },
        "table_counts": table_counts,
        "pages": pages,
        "queries": queries,
        "explain_plans": explain_plans,
        "all_passed": all_passed,
    }

    report_text = format_report(payload)
    print(report_text, end="")

    if args.out_json:
        out_json = Path(args.out_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    if args.out_txt:
        out_txt = Path(args.out_txt)
        out_txt.parent.mkdir(parents=True, exist_ok=True)
        out_txt.write_text(report_text, encoding="utf-8")

    for item in pages:
        assert item["passed"], (
            f"NFR-05 failed for {item['name']}: max_ms={item['max_ms']}"
        )
    for item in queries:
        assert item["passed"], (
            f"NFR-05 failed for {item['code']}: max_ms={item['max_ms']}"
        )


if __name__ == "__main__":
    main()
