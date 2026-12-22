"""NFR-03 timing of the complex queries (Ahmet Selim Sahinturk).

Measures the pages that show budget analysis, reports, goals and the
transaction monitor, checks them against the 2-second target and prints the
EXPLAIN ANALYZE plans of Q-01, Q-05, Q-06 and Q-10. Read-only.

    python tests/perf_nfr03.py            # timings and plans
    python tests/perf_nfr03.py --no-plans # timings only

For the 10x data set load a second database with populate.py --scale 10 and
set DB_NAME before running the script.
"""
import argparse
import statistics
import sys
import time
from datetime import date, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import app  # noqa: E402
from db import fetch_all, fetch_one, read_query  # noqa: E402

LIMIT_MS = 2000
RUNS = 5


def client_for(user_id):
    """A test client with a logged-in session."""
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
    return client


def time_ms(action):
    """Median and maximum duration of RUNS calls after one warm-up."""
    action()
    times = []
    for _ in range(RUNS):
        start = time.perf_counter()
        action()
        times.append((time.perf_counter() - start) * 1000)
    return statistics.median(times), max(times)


def page_loader(client, path):
    """A function that loads one page and checks the status."""
    def load():
        response = client.get(path)
        assert response.status_code == 200, (path, response.status_code)
    return load


def main():
    """Print timings and plans; exit with 1 if a page is too slow."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--no-plans", action="store_true")
    options = parser.parse_args()

    admin = fetch_one("SELECT user_id FROM Users "
                      "WHERE role = 'Admin' AND is_active LIMIT 1")
    member = fetch_one(
        "SELECT bm.user_id, bm.budget_id FROM BudgetMembers bm "
        "JOIN Users u ON u.user_id = bm.user_id AND u.is_active "
        "JOIN Transactions t ON t.budget_id = bm.budget_id "
        "WHERE bm.is_active GROUP BY bm.user_id, bm.budget_id "
        "ORDER BY COUNT(*) DESC, bm.user_id LIMIT 1")
    assert admin and member, "Run populate.py first."
    count = fetch_one("SELECT COUNT(*) AS n FROM Transactions")["n"]
    print(f"{count} transactions, limit {LIMIT_MS} ms, {RUNS} runs\n")

    today = date.today()
    q06 = {"date_from": today - timedelta(days=90), "date_to": today,
           "filter_user_id": None, "category_id": None, "min_amount": 100,
           "max_amount": None, "limit": 26, "offset": 0}
    user_c = client_for(member["user_id"])
    admin_c = client_for(admin["user_id"])
    budget = member["budget_id"]
    pages = (
        ("Q-01 shared budgets", user_c, "/budgets/"),
        ("Q-10 budget vs limit", user_c, f"/budgets/{budget}/limits"),
        ("Q-03/Q-04 reports", user_c, "/reports"),
        ("Q-05 savings goals", user_c, "/goals/"),
        ("Q-06 monitor, page 1", admin_c, "/admin/transactions"),
        ("Q-06 monitor, page 100", admin_c, "/admin/transactions?page=100"),
        ("Q-06 monitor, filtered", admin_c,
         f"/admin/transactions?date_from={q06['date_from']}&min_amount=100"),
        ("Default categories", admin_c, "/admin/categories"),
    )
    slow = 0
    print(f"{'Page':<26}{'median ms':>10}{'max ms':>10}")
    for label, client, path in pages:
        median, worst = time_ms(page_loader(client, path))
        slow += worst >= LIMIT_MS
        print(f"{label:<26}{median:>10.1f}{worst:>10.1f}  "
              f"{'OK' if worst < LIMIT_MS else 'TOO SLOW'}")

    if not options.no_plans:
        for name, params in (
            ("q01_my_shared_budgets", {"user_id": member["user_id"]}),
            ("q05_goal_progress", {"filter_user_id": None}),
            ("q06_admin_transaction_monitor", q06),
            ("q10_budget_vs_limit", {"budget_id": budget}),
        ):
            print(f"\n--- EXPLAIN ANALYZE {name} ---")
            for row in fetch_all("EXPLAIN ANALYZE " + read_query(name),
                                 params):
                print(row["QUERY PLAN"])
    sys.exit(1 if slow else 0)


if __name__ == "__main__":
    main()
