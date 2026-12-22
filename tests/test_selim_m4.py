"""Tests for Ahmet Selim Sahinturk's parts (FR-02, FR-06, FR-10, NFR-06).

Run directly against a populated PostgreSQL database (.env settings):
    python tests/test_selim_m4.py

The script creates its own users and categories and deletes them (and
everything that belongs to them) at the end; sample data is not changed.
"""
import sys
import threading
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import psycopg2

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import app  # noqa: E402
from db import execute, fetch_all, fetch_one, read_query  # noqa: E402
from transactions import DELETE_TX_SQL, INSERT_TX_SQL  # noqa: E402

PREFIX = "selimtest_"
TOKEN = "test-token"
FUTURE = (date.today() + timedelta(days=200)).isoformat()
NEAR_MAX = Decimal("999999999999.00")  # Accounts.balance is NUMERIC(14,2)


def ok(message):
    """Print one passed check."""
    print(f"[PASS] {message}")


def cleanup():
    """Delete every row this script created."""
    params = {"p": PREFIX + "%"}
    own = "(SELECT user_id FROM Users WHERE username LIKE %(p)s)"
    accounts = f"(SELECT account_id FROM Accounts WHERE user_id IN {own})"
    for sql in (
        f"DELETE FROM Transactions WHERE account_id IN {accounts}",
        f"DELETE FROM FinancialGoals WHERE user_id IN {own}",
        f"DELETE FROM Accounts WHERE user_id IN {own}",
        "DELETE FROM Categories WHERE name LIKE %(p)s",
        "DELETE FROM Users WHERE username LIKE %(p)s",
    ):
        execute(sql, params)


def new_user(name, role="User"):
    """Insert a test user and return its id."""
    return execute(
        "INSERT INTO Users (username, email, password_hash, role) "
        "VALUES (%(u)s, %(e)s, 'not-a-real-hash', %(r)s) RETURNING user_id",
        {"u": PREFIX + name, "e": f"{PREFIX}{name}@example.com", "r": role},
    )[0]["user_id"]


def new_account(user_id, name, kind, balance):
    """Insert a test account and return its id."""
    return execute(
        "INSERT INTO Accounts (user_id, name, type, balance) "
        "VALUES (%(u)s, %(n)s, %(t)s, %(b)s) RETURNING account_id",
        {"u": user_id, "n": name, "t": kind, "b": balance},
    )[0]["account_id"]


def client_for(user_id):
    """A test client with a logged-in session."""
    client = app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["csrf_token"] = TOKEN
    return client


def post(client, path, **data):
    """POST a form with the CSRF token."""
    return client.post(path, data=dict(data, csrf_token=TOKEN))


def balance_of(account_id):
    """Current balance of an account."""
    return fetch_one("SELECT balance FROM Accounts WHERE account_id = %(a)s",
                     {"a": account_id})["balance"]


def transactions_of(account_id):
    """Number of transactions of an account."""
    return fetch_one("SELECT COUNT(*) AS n FROM Transactions "
                     "WHERE account_id = %(a)s", {"a": account_id})["n"]


@contextmanager
def expect(error):
    """Fail unless the block raises the given database error."""
    try:
        yield
    except error:
        return
    raise AssertionError(f"expected {error.__name__}")


def check_accounts(user, other, admin):
    """FR-02: admin guard, ownership and protected delete."""
    user_c, other_c = client_for(user), client_for(other)
    for path in ("/accounts/", "/accounts/new", "/goals/", "/goals/new"):
        assert client_for(admin).get(path).status_code == 403, path
        assert user_c.get(path).status_code == 200, path
    ok("Admin gets 403 on /accounts and /goals, a user gets 200")

    assert post(user_c, "/accounts/new", name="Wallet", type="cash",
                balance="10.50").status_code == 302
    wallet = fetch_one("SELECT account_id FROM Accounts WHERE user_id = "
                       "%(u)s AND name = 'Wallet'",
                       {"u": user})["account_id"]
    assert post(user_c, "/accounts/new", name="Wallet", type="cash",
                balance="1").status_code == 200  # duplicate name: form again
    assert post(other_c, f"/accounts/{wallet}/edit",
                name="Stolen").status_code == 404
    assert post(other_c, f"/accounts/{wallet}/delete").status_code == 404
    assert post(user_c, f"/accounts/{wallet}/delete").status_code == 302
    assert fetch_one("SELECT 1 AS x FROM Accounts WHERE account_id = %(a)s",
                     {"a": wallet}) is None
    ok("Accounts: create, duplicate name, foreign account 404, delete")


def check_goals(user, other):
    """FR-06: goal CRUD, validation, 1:1 rule and derived progress."""
    user_c, other_c = client_for(user), client_for(other)
    savings = new_account(user, "Savings", "savings", 250)
    cash = new_account(user, "Cash", "cash", 100)
    foreign = new_account(other, "Savings", "savings", 100)
    good = {"name": "Laptop", "target_amount": "1000", "deadline": FUTURE}

    for label, change in (
        ("empty name", {"name": " "}),
        ("negative target", {"target_amount": "-5"}),
        ("target is not a number", {"target_amount": "NaN"}),
        ("three decimals", {"target_amount": "1.001"}),
        ("past deadline", {"deadline": "2020-01-01"}),
        ("bad deadline", {"deadline": "soon"}),
        ("cash account", {"account_id": cash}),
        ("account of another user", {"account_id": foreign}),
        ("missing account", {"account_id": ""}),
    ):
        form = dict(good, account_id=savings)
        form.update(change)
        response = post(user_c, "/goals/new", **form)
        assert response.status_code == 200, label
        assert b'class="errors"' in response.data, label
    count = "SELECT COUNT(*) AS n FROM FinancialGoals WHERE user_id = %(u)s"
    assert fetch_one(count, {"u": user})["n"] == 0
    ok("Goals: 9 invalid forms are rejected with a message")

    assert post(user_c, "/goals/new", account_id=savings,
                **good).status_code == 302
    post(user_c, "/goals/new", account_id=savings, **good)
    assert fetch_one(count, {"u": user})["n"] == 1
    row = fetch_all(read_query("q05_goal_progress"),
                    {"filter_user_id": user})[0]
    assert row["progress_percentage"] == 25
    assert row["remaining_amount"] == 750
    ok("Goals: create, one goal per account, Q-05 progress = 25%")

    goal = row["goal_id"]
    assert user_c.get("/goals/").data.count(b"budget-card") == 1
    assert other_c.get(f"/goals/{goal}/edit").status_code == 404
    assert post(other_c, f"/goals/{goal}/delete").status_code == 404
    assert post(user_c, f"/goals/{goal}/edit", name="Car",
                target_amount="500", deadline=FUTURE).status_code == 302
    row = fetch_all(read_query("q05_goal_progress"),
                    {"filter_user_id": user})[0]
    assert (row["goal_name"], row["progress_percentage"]) == ("Car", 50)

    # an expired goal can still be corrected without moving its deadline
    execute("UPDATE FinancialGoals SET deadline = '2020-01-01' "
            "WHERE goal_id = %(g)s", {"g": goal})
    assert post(user_c, f"/goals/{goal}/edit", name="Car",
                target_amount="600", deadline="2020-01-01"
                ).status_code == 302
    assert b"Expired" in user_c.get("/goals/").data

    assert post(user_c, f"/goals/{goal}/delete").status_code == 302
    assert fetch_one(count, {"u": user})["n"] == 0
    assert balance_of(savings) == 250
    ok("Goals: edit, foreign goal 404, delete keeps the account")


def check_admin_pages(user, admin):
    """FR-10: role guard, Q-06 filters and default categories."""
    user_c, admin_c = client_for(user), client_for(admin)
    monitor, categories = "/admin/transactions", "/admin/categories"
    for path in (monitor, categories):
        assert user_c.get(path).status_code == 403
        assert admin_c.get(path).status_code == 200
        assert app.test_client().get(path).status_code == 302
    assert post(user_c, categories, name=PREFIX + "x").status_code == 403
    assert admin_c.post(monitor).status_code in (400, 405)
    ok("Admin pages: admin 200, user 403, anonymous to /login, read-only")

    for query in ("date_from=x", "min_amount=abc", "username=nobody_here",
                  "category_id=999999", "min_amount=9&max_amount=1",
                  "date_from=2026-02-01&date_to=2026-01-01"):
        page = admin_c.get(f"{monitor}?{query}")
        assert page.status_code == 200, query
        assert b'class="errors"' in page.data, query
    sample = fetch_one(
        "SELECT u.user_id, u.username, t.category_id, t.date, t.amount "
        "FROM Transactions t JOIN Accounts a USING (account_id) "
        "JOIN Users u ON u.user_id = a.user_id LIMIT 1")
    rows = fetch_all(read_query("q06_admin_transaction_monitor"), {
        "date_from": sample["date"], "date_to": sample["date"],
        "filter_user_id": sample["user_id"],
        "category_id": sample["category_id"],
        "min_amount": sample["amount"], "max_amount": sample["amount"],
        "limit": 50, "offset": 0})
    assert rows and all(r["username"] == sample["username"]
                        and r["amount"] == sample["amount"] for r in rows)
    page = admin_c.get(monitor, query_string={
        "username": sample["username"], "date_from": sample["date"],
        "date_to": sample["date"], "category_id": sample["category_id"]})
    assert b'class="errors"' not in page.data
    assert sample["username"].encode() in page.data
    assert admin_c.get(monitor + "?page=99999999999").status_code == 200
    ok("Q-06 page: all filters, invalid filters and paging")

    name = PREFIX + "cat"
    assert post(admin_c, categories, name=name).status_code == 302
    assert b"exists" in post(admin_c, categories, name=name).data
    cat = fetch_one("SELECT category_id, is_default, user_id FROM Categories "
                    "WHERE name = %(n)s", {"n": name})
    assert cat["is_default"] and cat["user_id"] is None
    url = f"{categories}/{cat['category_id']}"
    assert post(admin_c, url + "/edit", name=name + "2").status_code == 302

    account = new_account(user, "Cat test", "cash", 100)
    execute(INSERT_TX_SQL, tx_params(user, account, cat["category_id"], "5"))
    post(admin_c, url + "/delete")
    exists = "SELECT 1 AS x FROM Categories WHERE category_id = %(c)s"
    assert fetch_one(exists, {"c": cat["category_id"]})
    execute("DELETE FROM Transactions WHERE account_id = %(a)s",
            {"a": account})
    post(admin_c, url + "/delete")
    assert fetch_one(exists, {"c": cat["category_id"]}) is None

    custom = fetch_one("SELECT category_id FROM Categories "
                       "WHERE NOT is_default LIMIT 1")
    if custom:
        url = f"{categories}/{custom['category_id']}"
        assert admin_c.get(url + "/edit").status_code == 404
        post(admin_c, url + "/delete")
        assert fetch_one(exists, {"c": custom["category_id"]})
    ok("Default categories: add, rename, delete only when unused; "
       "custom categories are protected")


def tx_params(user_id, account_id, category_id, amount, kind="income",
              budget_id=None):
    """Parameters of INSERT_TX_SQL (transactions.py)."""
    return {"user_id": user_id, "account_id": account_id,
            "category_id": category_id, "budget_id": budget_id,
            "amount": amount, "date": date.today(), "type": kind,
            "description": "test"}


def check_reliability(user):
    """NFR-06: an error in the middle of a write must change nothing."""
    category = fetch_one("SELECT category_id FROM Categories "
                         "WHERE is_default LIMIT 1")["category_id"]
    out_of_range = psycopg2.errors.NumericValueOutOfRange

    # The INSERT part succeeds, then the balance UPDATE overflows.
    account = new_account(user, "Overflow", "bank", NEAR_MAX)
    with expect(out_of_range):
        execute(INSERT_TX_SQL, tx_params(user, account, category, "5000"))
    assert transactions_of(account) == 0
    assert balance_of(account) == NEAR_MAX
    ok("Rollback on insert: no transaction row, balance unchanged")

    # The DELETE part succeeds, then the balance UPDATE overflows.
    account = new_account(user, "Underflow", "bank", 0)
    execute(INSERT_TX_SQL, tx_params(user, account, category, "5000"))
    execute("UPDATE Accounts SET balance = %(b)s WHERE account_id = %(a)s",
            {"b": -NEAR_MAX, "a": account})
    tx_id = fetch_one("SELECT transaction_id FROM Transactions WHERE "
                      "account_id = %(a)s", {"a": account})["transaction_id"]
    with expect(out_of_range):
        execute(DELETE_TX_SQL, {"transaction_id": tx_id, "user_id": user})
    assert transactions_of(account) == 1
    assert balance_of(account) == -NEAR_MAX
    ok("Rollback on delete: transaction kept, balance unchanged")

    # A constraint error (amount must be positive).
    account = new_account(user, "Check", "bank", 100)
    with expect(psycopg2.errors.CheckViolation):
        execute(INSERT_TX_SQL, tx_params(user, account, category, "-1"))
    assert transactions_of(account) == 0 and balance_of(account) == 100
    ok("Rollback on a CHECK violation: nothing is saved")

    # Parallel writes to one account: no update may be lost.
    account = new_account(user, "Parallel", "bank", 0)
    workers = [threading.Thread(target=execute, args=(
        INSERT_TX_SQL, tx_params(user, account, category, "1.25")))
        for _ in range(20)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert transactions_of(account) == 20 and balance_of(account) == 25
    ok("20 parallel transactions: balance equals the sum of the rows")

    # Deleting an account with history is refused by page and database.
    post(client_for(user), f"/accounts/{account}/delete")
    with expect(psycopg2.errors.ForeignKeyViolation):
        execute("DELETE FROM Accounts WHERE account_id = %(a)s",
                {"a": account})
    assert transactions_of(account) == 20
    ok("An account with transactions cannot be deleted")


def main():
    """Run all checks and always remove the test data."""
    cleanup()
    try:
        user, other = new_user("user"), new_user("other")
        admin = new_user("admin", "Admin")
        check_accounts(user, other, admin)
        check_goals(user, other)
        check_admin_pages(user, admin)
        check_reliability(user)
    finally:
        cleanup()
    print("\nAll checks passed.")


if __name__ == "__main__":
    main()
