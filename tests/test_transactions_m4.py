"""Tests for Transactions, Categories, Reports and URL hardening (M4).

Covers FR-03 (personal & shared-budget transactions, atomic balance updates,
edit across accounts, filters, pagination), FR-05 (custom category CRUD and
default protection), FR-11 (Q-03/Q-04 reports), and HTTP 500 regression
guards in transactions.py and app.py.

Run directly against a populated PostgreSQL database (.env settings):
    python tests/test_transactions_m4.py

All temporary test rows use the ``txtest_`` prefix and are deleted at the
end so sample data stays unchanged.
"""
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import app  # noqa: E402
from db import execute, fetch_one  # noqa: E402

PREFIX = "txtest_"
TOKEN = "txtest-csrf-token"


def ok(msg):
    """Print one passed check."""
    print(f"[PASS] {msg}")


def cleanup():
    """Remove every temporary row created by this test script."""
    params = {"p": PREFIX + "%"}
    users = "(SELECT user_id FROM Users WHERE username LIKE %(p)s)"
    accs = f"(SELECT account_id FROM Accounts WHERE user_id IN {users})"
    buds = f"(SELECT budget_id FROM SharedBudgets WHERE owner_id IN {users})"
    for sql in (
        f"DELETE FROM Transactions WHERE account_id IN {accs}",
        f"DELETE FROM RecurringPayments WHERE account_id IN {accs}",
        f"DELETE FROM FinancialGoals WHERE user_id IN {users}",
        f"DELETE FROM Contributions WHERE budget_id IN {buds} "
        f"OR user_id IN {users}",
        f"DELETE FROM SpendingLimits WHERE budget_id IN {buds}",
        f"DELETE FROM BudgetMembers WHERE budget_id IN {buds} "
        f"OR user_id IN {users}",
        f"DELETE FROM SharedBudgets WHERE budget_id IN {buds}",
        f"DELETE FROM Accounts WHERE account_id IN {accs}",
        f"DELETE FROM Categories WHERE user_id IN {users}",
        "DELETE FROM Users WHERE username LIKE %(p)s",
    ):
        execute(sql, params)


def new_user(suffix, role="User"):
    """Insert a temporary user and return its user_id."""
    return execute(
        "INSERT INTO Users (username, email, password_hash, role) "
        "VALUES (%(u)s, %(e)s, 'not-a-hash', %(r)s) RETURNING user_id",
        {"u": PREFIX + suffix, "e": f"{PREFIX}{suffix}@example.com",
         "r": role},
    )[0]["user_id"]


def new_account(user_id, name, kind, balance):
    """Insert a temporary account and return its account_id."""
    return execute(
        "INSERT INTO Accounts (user_id, name, type, balance) "
        "VALUES (%(u)s, %(n)s, %(t)s, %(b)s) RETURNING account_id",
        {"u": user_id, "n": name, "t": kind, "b": balance},
    )[0]["account_id"]


def client_for(user_id):
    """Return a logged-in Flask test client with a known CSRF token."""
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["csrf_token"] = TOKEN
    return client


def post(client, path, **data):
    """Send a CSRF-authenticated POST request."""
    return client.post(path, data=dict(data, csrf_token=TOKEN))


def balance_of(account_id):
    """Return current balance of an account."""
    return fetch_one(
        "SELECT balance FROM Accounts WHERE account_id = %(a)s",
        {"a": account_id},
    )["balance"]


def check_auth_and_empty_user(user_id, admin_id):
    """Verify anonymous redirects, Admin 403, and empty-user 200 renders."""
    anon = app.test_client()
    user_c = client_for(user_id)
    admin_c = client_for(admin_id)
    paths = ("/dashboard", "/transactions", "/transactions/new",
             "/categories", "/reports")
    for path in paths:
        r_anon = anon.get(path)
        assert r_anon.status_code == 302
        assert "/login" in r_anon.headers.get("Location", "")
        assert admin_c.get(path).status_code == 403, path
        assert user_c.get(path).status_code == 200, path
    ok("Auth/RBAC & empty user: anon 302, Admin 403, empty user 200")


def check_transactions_and_filters(user_id, other_id):
    """FR-03: personal/shared create, atomic edit, filters, delete."""
    user_c = client_for(user_id)
    other_c = client_for(other_id)
    today = date.today()
    a1 = new_account(user_id, "Checking", "bank", Decimal("1000.00"))
    a2 = new_account(user_id, "Cash Box", "cash", Decimal("500.00"))
    groceries = fetch_one(
        "SELECT category_id FROM Categories "
        "WHERE is_default AND name = 'Groceries'"
    )["category_id"]
    salary = fetch_one(
        "SELECT category_id FROM Categories "
        "WHERE is_default AND name = 'Salary'"
    )["category_id"]
    custom_cat = execute(
        "INSERT INTO Categories (name, is_default, user_id) "
        "VALUES (%(n)s, FALSE, %(u)s) RETURNING category_id",
        {"n": PREFIX + "Hobby", "u": user_id},
    )[0]["category_id"]

    # Create a shared budget owned by user_id
    r_bud = post(
        user_c, "/budgets/new", name=PREFIX + "House", total_limit="1000.00",
        start_date=(today - timedelta(days=10)).isoformat(),
        end_date=(today + timedelta(days=40)).isoformat(),
    )
    assert r_bud.status_code == 302
    budget_id = fetch_one(
        "SELECT budget_id FROM SharedBudgets WHERE owner_id = %(u)s",
        {"u": user_id},
    )["budget_id"]

    # Validation errors must return HTTP 400
    assert post(
        user_c, "/transactions/new", account_id=a1, category_id=groceries,
        type="expense", amount="-10", date=today.isoformat(), budget_id="",
    ).status_code == 400
    assert post(
        user_c, "/transactions/new", account_id=a1, category_id=groceries,
        type="income", amount="50", date=today.isoformat(),
        budget_id=budget_id,
    ).status_code == 400
    assert post(
        user_c, "/transactions/new", account_id=a1, category_id=custom_cat,
        type="expense", amount="50", date=today.isoformat(),
        budget_id=budget_id,
    ).status_code == 400
    assert post(
        user_c, "/transactions/new", account_id=a1, category_id=groceries,
        type="expense", amount="50",
        date=(today + timedelta(days=90)).isoformat(), budget_id=budget_id,
    ).status_code == 400
    ok("FR-03: invalid personal & shared-budget transactions return 400")

    # Personal income (+250 on a1 -> 1250.00)
    assert post(
        user_c, "/transactions/new", account_id=a1, category_id=salary,
        type="income", amount="250.00", date=today.isoformat(), budget_id="",
        description="Bonus",
    ).status_code == 302
    assert balance_of(a1) == Decimal("1250.00")

    # Shared-budget expense (-120 on a1 -> 1130.00)
    assert post(
        user_c, "/transactions/new", account_id=a1, category_id=groceries,
        type="expense", amount="120.00", date=today.isoformat(),
        budget_id=budget_id, description="Weekly groceries",
    ).status_code == 302
    assert balance_of(a1) == Decimal("1130.00")
    lim_html = user_c.get(
        f"/budgets/{budget_id}/spending-limits"
    ).get_data(as_text=True)
    assert "Groceries" in lim_html and "120.00" in lim_html
    ok("FR-03: personal income + shared-budget expense update balance & Q-08")

    # Filters + URL hardening (no HTTP 500 on ?endpoint=foo or huge page)
    f_shared = user_c.get(
        f"/transactions?budget_id={budget_id}"
    ).get_data(as_text=True)
    f_personal = user_c.get(
        "/transactions?budget_id=none"
    ).get_data(as_text=True)
    assert "Weekly groceries" in f_shared and "Bonus" not in f_shared
    assert "Bonus" in f_personal and "Weekly groceries" not in f_personal
    for bad_url in (
        "/transactions?endpoint=foo",
        "/transactions?_external=1",
        "/transactions?page=999999999999999",
        f"/transactions?account_id={a1}&type=expense"
        f"&date_from={today.isoformat()}&date_to={today.isoformat()}",
    ):
        assert user_c.get(bad_url).status_code == 200, bad_url
    ok("FR-03: filters & URL param allowlist (?endpoint=foo, huge page)")

    # Atomic edit across accounts + type flip (a1 +120 -> 1250, a2 +200 -> 700)
    tx_id = fetch_one(
        "SELECT transaction_id FROM Transactions "
        "WHERE account_id = %(a)s AND budget_id = %(b)s",
        {"a": a1, "b": budget_id},
    )["transaction_id"]
    assert other_c.get(f"/transactions/{tx_id}/edit").status_code == 404
    assert post(other_c, f"/transactions/{tx_id}/delete").status_code == 302
    assert fetch_one(
        "SELECT 1 AS ok FROM Transactions WHERE transaction_id = %(t)s",
        {"t": tx_id},
    ) is not None
    assert balance_of(a1) == Decimal("1130.00")
    assert post(
        user_c, f"/transactions/{tx_id}/edit", account_id=a2,
        category_id=salary, type="income", amount="200.00",
        date=today.isoformat(), budget_id="", description="Refund moved",
    ).status_code == 302
    assert balance_of(a1) == Decimal("1250.00")
    assert balance_of(a2) == Decimal("700.00")
    ok("FR-03: atomic edit moves both balances and isolates foreign users")

    # Atomic delete reverses balance (a2: 700 -> 500)
    assert post(user_c, f"/transactions/{tx_id}/delete").status_code == 302
    assert balance_of(a2) == Decimal("500.00")
    ok("FR-03: atomic delete restores account balance")

    return a1, custom_cat, groceries


def check_categories_and_reports(user_id, account_id, custom_cat, default_cat):
    """FR-05 custom category CRUD + FR-11 Q-03/Q-04 reports."""
    user_c = client_for(user_id)
    today = date.today().isoformat()

    # Create a second custom category, then test duplicate rename rejection
    assert post(
        user_c, "/categories", name=PREFIX + "Second"
    ).status_code == 302
    assert post(
        user_c, "/categories", name=""
    ).status_code == 400
    assert post(
        user_c, f"/categories/{custom_cat}/rename", name=PREFIX + "Second"
    ).status_code == 302
    assert fetch_one(
        "SELECT name FROM Categories WHERE category_id = %(c)s",
        {"c": custom_cat},
    )["name"] == PREFIX + "Hobby"

    # Valid rename succeeds; default category cannot be renamed or deleted
    assert post(
        user_c, f"/categories/{custom_cat}/rename", name=PREFIX + "Renamed"
    ).status_code == 302
    assert fetch_one(
        "SELECT name FROM Categories WHERE category_id = %(c)s",
        {"c": custom_cat},
    )["name"] == PREFIX + "Renamed"
    post(user_c, f"/categories/{default_cat}/rename", name="HackedDefault")
    post(user_c, f"/categories/{default_cat}/delete")
    assert fetch_one(
        "SELECT name FROM Categories WHERE category_id = %(c)s",
        {"c": default_cat},
    )["name"] == "Groceries"

    # Category in use cannot be deleted; once unused it deletes cleanly
    assert post(
        user_c, "/transactions/new", account_id=account_id,
        category_id=custom_cat, type="expense", amount="15.00", date=today,
        budget_id="", description="Pin category",
    ).status_code == 302
    post(user_c, f"/categories/{custom_cat}/delete")
    assert fetch_one(
        "SELECT 1 AS ok FROM Categories WHERE category_id = %(c)s",
        {"c": custom_cat},
    ) is not None
    execute("DELETE FROM Transactions WHERE category_id = %(c)s",
            {"c": custom_cat})
    post(user_c, f"/categories/{custom_cat}/delete")
    assert fetch_one(
        "SELECT 1 AS ok FROM Categories WHERE category_id = %(c)s",
        {"c": custom_cat},
    ) is None
    ok("FR-05: custom category create/rename/delete & default protection")

    # FR-11 reports (valid and invalid date ranges)
    assert user_c.get("/reports").status_code == 200
    assert user_c.get(
        "/reports?date_from=2026-12-01&date_to=2026-01-01"
    ).status_code == 200
    assert user_c.get(
        "/reports?date_from=bad&date_to=bad"
    ).status_code == 200
    ok("FR-11: /reports (Q-03 & Q-04) renders cleanly for valid/invalid dates")


def check_admin_query_hardening(admin_id):
    """app.py query_params clamps huge ints and NaN/Inf floats (no 500)."""
    admin_c = client_for(admin_id)
    for url in (
        "/queries/q06_admin_transaction_monitor"
        "?filter_user_id=99999999999999999999&min_amount=nan&max_amount=inf",
        "/queries/q01_my_shared_budgets?user_id=99999999999999999999",
        "/queries/q10_budget_vs_limit?budget_id=99999999999999999999",
    ):
        resp = admin_c.get(url)
        assert resp.status_code == 200, (url, resp.status_code)
    ok("app.py: /queries/* clamps 32-bit ints & NaN/Inf floats (no HTTP 500)")


def main():
    """Run all FR-03/FR-05/FR-11 and hardening checks."""
    cleanup()
    try:
        user_id = new_user("user")
        other_id = new_user("other")
        admin_id = new_user("admin", role="Admin")
        check_auth_and_empty_user(user_id, admin_id)
        acc_id, custom_cat, default_cat = check_transactions_and_filters(
            user_id, other_id
        )
        check_categories_and_reports(user_id, acc_id, custom_cat, default_cat)
        check_admin_query_hardening(admin_id)
    finally:
        cleanup()
    print("\nALL TRANSACTIONS M4 TESTS PASSED.")


if __name__ == "__main__":
    main()
