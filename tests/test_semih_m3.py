"""End-to-end verification tests for Semih Tutus's Milestone 3 work.

Run directly against a live PostgreSQL database (configured via .env or
environment variables such as DB_NAME):
    python tests/test_semih_m3.py
"""
import calendar
import re
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import app  # noqa: E402
from db import fetch_all, fetch_one, read_query  # noqa: E402
from run_recurring_job import process_due_payments  # noqa: E402

SAMPLE_PASSWORD = "Password123!"
CSRF_RE = re.compile(r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"')


def extract_csrf(html):
    """Return the hidden CSRF token from rendered HTML."""
    match = CSRF_RE.search(html)
    assert match, "Expected csrf_token hidden input in HTML response."
    return match.group(1)


def login_client(identifier, password=SAMPLE_PASSWORD):
    """Create a Flask test client logged in as the given user."""
    client = app.test_client()
    get_resp = client.get("/login")
    assert get_resp.status_code == 200, (
        f"GET /login returned {get_resp.status_code}"
    )
    csrf = extract_csrf(get_resp.get_data(as_text=True))
    post_resp = client.post(
        "/login",
        data={
            "csrf_token": csrf,
            "identifier": identifier,
            "password": password,
        },
        follow_redirects=False,
    )
    assert post_resp.status_code == 302, (
        f"POST /login for {identifier} returned {post_resp.status_code}"
    )
    profile_resp = client.get("/profile")
    assert profile_resp.status_code == 200, (
        f"GET /profile after login returned {profile_resp.status_code}"
    )
    return client, extract_csrf(profile_resp.get_data(as_text=True))


def advance_date(orig_date, frequency):
    """Mirror PostgreSQL date + interval arithmetic for frequency."""
    if frequency == "daily":
        return orig_date + timedelta(days=1)
    if frequency == "weekly":
        return orig_date + timedelta(days=7)
    if frequency == "monthly":
        month_zero = orig_date.month  # already 1..12 -> next month 0-based
        year = orig_date.year + (month_zero // 12)
        month = (month_zero % 12) + 1
        max_day = calendar.monthrange(year, month)[1]
        return date(year, month, min(orig_date.day, max_day))
    if frequency == "yearly":
        year = orig_date.year + 1
        max_day = calendar.monthrange(year, orig_date.month)[1]
        return date(year, orig_date.month, min(orig_date.day, max_day))
    raise ValueError(f"Unsupported frequency: {frequency}")


def discover_fixtures():
    """Select real sample users, budget, and categories from PostgreSQL."""
    budget = fetch_one(
        "SELECT b.budget_id, b.name AS budget_name,"
        " mgr.user_id AS manager_id, um.username AS manager_username,"
        " reg.user_id AS regular_id, ur.username AS regular_username "
        "FROM SharedBudgets b "
        "JOIN BudgetMembers mgr"
        " ON mgr.budget_id = b.budget_id"
        " AND mgr.role = 'Budget Manager'"
        " AND mgr.is_active "
        "JOIN Users um"
        " ON um.user_id = mgr.user_id"
        " AND um.is_active AND um.role = 'User' "
        "JOIN BudgetMembers reg"
        " ON reg.budget_id = b.budget_id"
        " AND reg.role = 'Regular'"
        " AND reg.is_active "
        "JOIN Users ur"
        " ON ur.user_id = reg.user_id"
        " AND ur.is_active AND ur.role = 'User' "
        "WHERE EXISTS ("
        " SELECT 1 FROM Transactions t"
        " JOIN Categories c ON c.category_id = t.category_id"
        " WHERE t.budget_id = b.budget_id"
        "  AND t.type = 'expense'"
        "  AND c.is_default"
        "  AND NOT EXISTS ("
        "   SELECT 1 FROM SpendingLimits sl"
        "   WHERE sl.budget_id = t.budget_id"
        "    AND sl.category_id = t.category_id"
        "  )"
        ") "
        "AND EXISTS ("
        " SELECT 1 FROM SpendingLimits sl WHERE sl.budget_id = b.budget_id"
        ") "
        "ORDER BY b.budget_id "
        "LIMIT 1"
    )
    assert budget is not None, (
        "No budget found with manager, regular member, existing limit, "
        "and Q-08 unguarded default category."
    )

    unguarded = fetch_all(
        read_query("q08_categories_without_limit"),
        {"budget_id": budget["budget_id"]},
    )
    assert unguarded, "Expected at least one Q-08 unguarded category."

    existing_limit = fetch_one(
        "SELECT limit_id, category_id, max_amount "
        "FROM SpendingLimits "
        "WHERE budget_id = %(budget_id)s "
        "ORDER BY limit_id LIMIT 1",
        {"budget_id": budget["budget_id"]},
    )
    assert existing_limit is not None, "Expected an existing spending limit."

    non_member = fetch_one(
        "SELECT u.user_id, u.username "
        "FROM Users u "
        "WHERE u.is_active AND u.role = 'User' "
        "AND NOT EXISTS ("
        " SELECT 1 FROM BudgetMembers bm"
        " WHERE bm.budget_id = %(budget_id)s"
        "  AND bm.user_id = u.user_id AND bm.is_active"
        ") "
        "AND EXISTS (SELECT 1 FROM Accounts a WHERE a.user_id = u.user_id) "
        "ORDER BY u.user_id LIMIT 1",
        {"budget_id": budget["budget_id"]},
    )
    assert non_member is not None, "Expected an active non-member user."

    admin = fetch_one(
        "SELECT user_id, username FROM Users "
        "WHERE role = 'Admin' AND is_active "
        "ORDER BY user_id LIMIT 1"
    )
    assert admin is not None, "Expected an active Admin user."

    custom_cat = fetch_one(
        "SELECT category_id, name FROM Categories "
        "WHERE NOT is_default ORDER BY category_id LIMIT 1"
    )
    assert custom_cat is not None, "Expected a non-default custom category."

    salary_cat = fetch_one(
        "SELECT category_id, name FROM Categories "
        "WHERE is_default AND name = 'Salary' LIMIT 1"
    )
    assert salary_cat is not None, (
        "Expected income default category 'Salary'."
    )

    regular_account = fetch_one(
        "SELECT account_id, name FROM Accounts "
        "WHERE user_id = %(user_id)s ORDER BY account_id LIMIT 1",
        {"user_id": budget["regular_id"]},
    )
    assert regular_account is not None, (
        "Expected regular user to own at least one account."
    )

    usable_cat = fetch_one(
        "SELECT category_id, name FROM Categories "
        "WHERE is_default OR user_id = %(user_id)s "
        "ORDER BY is_default DESC, category_id LIMIT 1",
        {"user_id": budget["regular_id"]},
    )
    assert usable_cat is not None, "Expected a usable category."

    return {
        "budget": budget,
        "unguarded": unguarded[0],
        "existing_limit": existing_limit,
        "non_member": non_member,
        "admin": admin,
        "custom_cat": custom_cat,
        "salary_cat": salary_cat,
        "regular_account": regular_account,
        "usable_cat": usable_cat,
    }


def pass_line(name):
    """Print standardized PASS line."""
    print(f"[PASS] {name}")


def assert_security_headers(resp, label):
    """Assert NFR-01 security headers are present on an HTML response."""
    assert resp.headers.get("Content-Security-Policy"), (
        f"{label}: missing Content-Security-Policy"
    )
    assert resp.headers.get("X-Content-Type-Options") == "nosniff", (
        f"{label}: expected X-Content-Type-Options: nosniff"
    )
    assert resp.headers.get("X-Frame-Options") == "DENY", (
        f"{label}: expected X-Frame-Options: DENY"
    )
    assert resp.headers.get("Referrer-Policy") == "same-origin", (
        f"{label}: expected Referrer-Policy: same-origin"
    )
    assert "no-store" in resp.headers.get("Cache-Control", ""), (
        f"{label}: expected Cache-Control: no-store"
    )


def test_auth_and_csrf(fx):
    """Verify authentication, role isolation, and CSRF enforcement."""
    budget_id = fx["budget"]["budget_id"]
    anon = app.test_client()

    r1 = anon.get("/recurring/", follow_redirects=False)
    assert r1.status_code == 302 and "/login" in r1.headers["Location"]
    r2 = anon.get(
        f"/budgets/{budget_id}/spending-limits", follow_redirects=False
    )
    assert r2.status_code == 302 and "/login" in r2.headers["Location"]
    pass_line(
        "Auth: anonymous GET /recurring/ and /spending-limits -> /login"
    )

    reg_client, reg_csrf = login_client(fx["budget"]["regular_username"])
    no_csrf = reg_client.post(
        "/recurring/new",
        data={"name": "Missing CSRF"},
        follow_redirects=False,
    )
    assert no_csrf.status_code == 400
    pass_line("CSRF: logged-in POST without csrf_token returns 400")

    admin_client, _ = login_client(fx["admin"]["username"])
    assert admin_client.get("/recurring/").status_code == 403
    lim_url = f"/budgets/{budget_id}/spending-limits"
    assert admin_client.get(lim_url).status_code == 403
    pass_line("Auth: Admin blocked (403) from /recurring/ and limits")

    non_client, _ = login_client(fx["non_member"]["username"])
    assert non_client.get(lim_url).status_code == 404
    pass_line("Isolation: non-member GET spending-limits returns 404")

    assert reg_client.get("/recurring/admin/job").status_code == 403
    run_resp = reg_client.post(
        "/recurring/admin/run",
        data={"csrf_token": reg_csrf},
        follow_redirects=False,
    )
    assert run_resp.status_code == 403
    pass_line("Auth: regular user blocked (403) from admin recurring job")

    lim_resp = reg_client.get(lim_url)
    assert lim_resp.status_code == 200
    assert_security_headers(lim_resp, lim_url)
    rec_resp = reg_client.get("/recurring/")
    assert rec_resp.status_code == 200
    assert_security_headers(rec_resp, "/recurring/")
    pass_line(
        "NFR-01: security headers verified on spending-limits and /recurring/"
    )


def test_spending_limits_and_q08(fx):
    """Verify FR-08 spending limits CRUD, RBAC, and Q-08 live updates."""
    budget_id = fx["budget"]["budget_id"]
    existing_limit_id = fx["existing_limit"]["limit_id"]
    unguarded_cat = fx["unguarded"]
    cat_id = unguarded_cat["category_id"]

    reg_client, reg_csrf = login_client(fx["budget"]["regular_username"])
    reg_get = reg_client.get(f"/budgets/{budget_id}/spending-limits")
    assert reg_get.status_code == 200
    reg_html = reg_get.get_data(as_text=True)
    assert "Configured spending limits" in reg_html
    assert "Categories without a spending limit (Q-08)" in reg_html
    assert f'action="/budgets/{budget_id}/spending-limits"' not in reg_html
    assert 'id="add-limit"' not in reg_html
    assert f"/budgets/{budget_id}/spending-limits/" not in reg_html
    pass_line("FR-08: Regular member views limits/Q-08 without edit controls")

    r_create = reg_client.post(
        f"/budgets/{budget_id}/spending-limits",
        data={
            "csrf_token": reg_csrf,
            "category_id": str(cat_id),
            "max_amount": "100.00",
        },
    )
    r_edit = reg_client.post(
        f"/budgets/{budget_id}/spending-limits/{existing_limit_id}/edit",
        data={"csrf_token": reg_csrf, "max_amount": "100.00"},
    )
    r_del = reg_client.post(
        f"/budgets/{budget_id}/spending-limits/{existing_limit_id}/delete",
        data={"csrf_token": reg_csrf},
    )
    assert r_create.status_code == 403
    assert r_edit.status_code == 403
    assert r_del.status_code == 403
    pass_line("FR-08: Regular member POST create/edit/delete return 403")

    mgr_client, mgr_csrf = login_client(fx["budget"]["manager_username"])
    mgr_get = mgr_client.get(f"/budgets/{budget_id}/spending-limits")
    assert mgr_get.status_code == 200
    assert unguarded_cat["category"] in mgr_get.get_data(as_text=True)
    pass_line("FR-08 & Q-08: Budget Manager sees unguarded Q-08 category")

    bad_amt = mgr_client.post(
        f"/budgets/{budget_id}/spending-limits",
        data={
            "csrf_token": mgr_csrf,
            "category_id": str(cat_id),
            "max_amount": "-50.00",
        },
    )
    assert bad_amt.status_code == 400
    assert "positive value" in bad_amt.get_data(as_text=True)
    pass_line("FR-08: negative max_amount rejected with 400")

    bad_cat = mgr_client.post(
        f"/budgets/{budget_id}/spending-limits",
        data={
            "csrf_token": mgr_csrf,
            "category_id": str(fx["custom_cat"]["category_id"]),
            "max_amount": "150.00",
        },
    )
    assert bad_cat.status_code == 400
    assert "default categories" in bad_cat.get_data(as_text=True)
    pass_line("FR-08: non-default custom category blocked with 400")

    salary_id = fx["salary_cat"]["category_id"]
    income_cat_resp = mgr_client.post(
        f"/budgets/{budget_id}/spending-limits",
        data={
            "csrf_token": mgr_csrf,
            "category_id": str(salary_id),
            "max_amount": "500.00",
        },
    )
    assert income_cat_resp.status_code == 400
    assert "expense default categories" in income_cat_resp.get_data(
        as_text=True
    )
    salary_row = fetch_one(
        "SELECT limit_id FROM SpendingLimits "
        "WHERE budget_id = %(budget_id)s AND category_id = %(category_id)s",
        {"budget_id": budget_id, "category_id": salary_id},
    )
    assert salary_row is None, "Income category limit must not be inserted."
    pass_line("FR-08: income default category 'Salary' blocked with 400")

    create_ok = mgr_client.post(
        f"/budgets/{budget_id}/spending-limits",
        data={
            "csrf_token": mgr_csrf,
            "category_id": str(cat_id),
            "max_amount": "250.00",
        },
        follow_redirects=False,
    )
    assert create_ok.status_code == 302
    created = fetch_one(
        "SELECT limit_id, max_amount FROM SpendingLimits "
        "WHERE budget_id = %(budget_id)s AND category_id = %(category_id)s",
        {"budget_id": budget_id, "category_id": cat_id},
    )
    assert created is not None
    assert created["max_amount"] == Decimal("250.00")
    q08_after_add = fetch_all(
        read_query("q08_categories_without_limit"),
        {"budget_id": budget_id},
    )
    assert all(r["category_id"] != cat_id for r in q08_after_add)
    pass_line("FR-08 & Q-08: limit created and category removed from Q-08")

    dup_resp = mgr_client.post(
        f"/budgets/{budget_id}/spending-limits",
        data={
            "csrf_token": mgr_csrf,
            "category_id": str(cat_id),
            "max_amount": "300.00",
        },
    )
    assert dup_resp.status_code == 400
    assert "already exists" in dup_resp.get_data(as_text=True)
    pass_line("FR-08: duplicate category limit rejected with 400")

    limit_id = created["limit_id"]
    edit_url = f"/budgets/{budget_id}/spending-limits/{limit_id}/edit"
    edit_get = mgr_client.get(edit_url)
    assert edit_get.status_code == 200
    bad_edit = mgr_client.post(
        edit_url,
        data={"csrf_token": mgr_csrf, "max_amount": "-10"},
        follow_redirects=False,
    )
    assert bad_edit.status_code == 400
    assert "positive value" in bad_edit.get_data(as_text=True)
    unchanged = fetch_one(
        "SELECT max_amount FROM SpendingLimits WHERE limit_id = %(lid)s",
        {"lid": limit_id},
    )
    assert unchanged["max_amount"] == Decimal("250.00")
    pass_line("FR-08: invalid edit_limit POST returns 400 and preserves DB")

    edit_post = mgr_client.post(
        f"/budgets/{budget_id}/spending-limits/{limit_id}/edit",
        data={"csrf_token": mgr_csrf, "max_amount": "375.50"},
        follow_redirects=False,
    )
    assert edit_post.status_code == 302
    updated = fetch_one(
        "SELECT max_amount FROM SpendingLimits WHERE limit_id = %(lid)s",
        {"lid": limit_id},
    )
    assert updated["max_amount"] == Decimal("375.50")
    pass_line("FR-08: Budget Manager edit limit updates max_amount")

    del_post = mgr_client.post(
        f"/budgets/{budget_id}/spending-limits/{limit_id}/delete",
        data={"csrf_token": mgr_csrf},
        follow_redirects=False,
    )
    assert del_post.status_code == 302
    gone = fetch_one(
        "SELECT limit_id FROM SpendingLimits WHERE limit_id = %(lid)s",
        {"lid": limit_id},
    )
    assert gone is None
    q08_after_del = fetch_all(
        read_query("q08_categories_without_limit"),
        {"budget_id": budget_id},
    )
    assert any(r["category_id"] == cat_id for r in q08_after_del)
    pass_line("FR-08 & Q-08: deleted limit restores category to Q-08")


def test_recurring_payments_crud(fx):
    """Verify FR-07 recurring payments CRUD, validation, and isolation."""
    owner_name = fx["budget"]["regular_username"]
    owner_client, owner_csrf = login_client(owner_name)
    acc_id = fx["regular_account"]["account_id"]
    cat_id = fx["usable_cat"]["category_id"]

    list_resp = owner_client.get("/recurring/")
    assert list_resp.status_code == 200
    pass_line("FR-07: regular user GET /recurring/ returns 200")

    future_date = (date.today() + timedelta(days=15)).isoformat()
    marker_name = "Test Semih M3 Subscription"

    bad_freq = owner_client.post(
        "/recurring/new",
        data={
            "csrf_token": owner_csrf,
            "name": marker_name,
            "account_id": str(acc_id),
            "category_id": str(cat_id),
            "amount": "25.00",
            "frequency": "hourly",
            "next_date": future_date,
        },
    )
    assert bad_freq.status_code == 400
    assert "Frequency must be" in bad_freq.get_data(as_text=True)

    bad_amt = owner_client.post(
        "/recurring/new",
        data={
            "csrf_token": owner_csrf,
            "name": marker_name,
            "account_id": str(acc_id),
            "category_id": str(cat_id),
            "amount": "0",
            "frequency": "monthly",
            "next_date": future_date,
        },
    )
    assert bad_amt.status_code == 400
    assert "positive value" in bad_amt.get_data(as_text=True)
    pass_line("FR-07: invalid new_recurring POST returns 400")

    create_resp = owner_client.post(
        "/recurring/new",
        data={
            "csrf_token": owner_csrf,
            "name": marker_name,
            "account_id": str(acc_id),
            "category_id": str(cat_id),
            "amount": "49.99",
            "frequency": "monthly",
            "next_date": future_date,
        },
        follow_redirects=False,
    )
    assert create_resp.status_code == 302
    created = fetch_one(
        "SELECT recurring_id, account_id, category_id, name, amount, "
        "frequency, next_date FROM RecurringPayments "
        "WHERE account_id = %(acc_id)s AND name = %(name)s "
        "ORDER BY recurring_id DESC LIMIT 1",
        {"acc_id": acc_id, "name": marker_name},
    )
    assert created is not None
    assert created["amount"] == Decimal("49.99")
    assert created["frequency"] == "monthly"
    pass_line("FR-07: recurring payment created in RecurringPayments")

    rec_id = created["recurring_id"]
    updated_date = (date.today() + timedelta(days=20)).isoformat()
    updated_name = "Test Semih M3 Updated"

    assert owner_client.get(f"/recurring/{rec_id}/edit").status_code == 200
    bad_edit_rec = owner_client.post(
        f"/recurring/{rec_id}/edit",
        data={
            "csrf_token": owner_csrf,
            "name": updated_name,
            "account_id": str(acc_id),
            "category_id": str(cat_id),
            "amount": "-15.00",
            "frequency": "weekly",
            "next_date": updated_date,
        },
        follow_redirects=False,
    )
    assert bad_edit_rec.status_code == 400
    assert "positive value" in bad_edit_rec.get_data(as_text=True)
    pass_line("FR-07: invalid edit_recurring POST returns 400")

    edit_resp = owner_client.post(
        f"/recurring/{rec_id}/edit",
        data={
            "csrf_token": owner_csrf,
            "name": updated_name,
            "account_id": str(acc_id),
            "category_id": str(cat_id),
            "amount": "59.99",
            "frequency": "weekly",
            "next_date": updated_date,
        },
        follow_redirects=False,
    )
    assert edit_resp.status_code == 302
    edited = fetch_one(
        "SELECT name, amount, frequency, next_date "
        "FROM RecurringPayments WHERE recurring_id = %(rid)s",
        {"rid": rec_id},
    )
    assert edited["name"] == updated_name
    assert edited["amount"] == Decimal("59.99")
    assert edited["frequency"] == "weekly"
    assert edited["next_date"].isoformat() == updated_date
    pass_line("FR-07: recurring payment edited and verified in DB")

    other_client, other_csrf = login_client(fx["non_member"]["username"])
    assert other_client.get(f"/recurring/{rec_id}/edit").status_code == 404
    other_post_edit = other_client.post(
        f"/recurring/{rec_id}/edit",
        data={
            "csrf_token": other_csrf,
            "name": "Hijack",
            "account_id": str(acc_id),
            "category_id": str(cat_id),
            "amount": "1.00",
            "frequency": "daily",
            "next_date": updated_date,
        },
    )
    assert other_post_edit.status_code == 404
    other_post_del = other_client.post(
        f"/recurring/{rec_id}/delete",
        data={"csrf_token": other_csrf},
    )
    assert other_post_del.status_code == 404
    pass_line("FR-07: cross-user edit/delete isolation returns 404")

    del_resp = owner_client.post(
        f"/recurring/{rec_id}/delete",
        data={"csrf_token": owner_csrf},
        follow_redirects=False,
    )
    assert del_resp.status_code == 302
    gone = fetch_one(
        "SELECT recurring_id FROM RecurringPayments "
        "WHERE recurring_id = %(rid)s",
        {"rid": rec_id},
    )
    assert gone is None
    pass_line("FR-07: owner deletes recurring payment cleanly")


def snapshot_db_state():
    """Return Transactions count, total Accounts balance, and due count."""
    tx_row = fetch_one("SELECT COUNT(*) AS cnt FROM Transactions")
    bal_row = fetch_one(
        "SELECT COALESCE(SUM(balance), 0) AS total FROM Accounts"
    )
    due_rows = fetch_all(
        "SELECT rp.recurring_id, rp.account_id, rp.amount, "
        "rp.frequency, rp.next_date "
        "FROM RecurringPayments rp "
        "JOIN Accounts a ON a.account_id = rp.account_id "
        "JOIN Users u ON u.user_id = a.user_id "
        "WHERE rp.next_date <= CURRENT_DATE AND u.is_active = TRUE "
        "ORDER BY rp.recurring_id"
    )
    return {
        "tx_count": int(tx_row["cnt"]),
        "balance_sum": Decimal(bal_row["total"]),
        "due_rows": due_rows,
        "due_count": len(due_rows),
    }


def test_q07_job_atomicity(fx):
    """Verify Q-07 dry-run rollback, single-pass commit, and catch-up."""
    snap0 = snapshot_db_state()
    assert snap0["due_count"] > 0, (
        "Expected active due recurring payments before Q-07 test "
        "(re-seed the DB if already consumed)."
    )

    dry = process_due_payments(dry_run=True)
    assert dry["dry_run"] is True
    assert dry["processed_payments"] == snap0["due_count"]
    assert dry["processed_payments"] > 0

    snap_after_dry = snapshot_db_state()
    assert snap_after_dry["tx_count"] == snap0["tx_count"]
    assert snap_after_dry["balance_sum"] == snap0["balance_sum"]
    assert snap_after_dry["due_count"] == snap0["due_count"]
    pass_line("Q-07 dry-run: processed > 0 and left DB 100% unchanged")

    admin_client, admin_csrf = login_client(fx["admin"]["username"])
    panel_resp = admin_client.get("/recurring/admin/job")
    assert panel_resp.status_code == 200

    run_resp = admin_client.post(
        "/recurring/admin/run",
        data={"csrf_token": admin_csrf},
        follow_redirects=False,
    )
    assert run_resp.status_code == 302

    snap1 = snapshot_db_state()
    expected_amount = sum(
        (Decimal(r["amount"]) for r in snap0["due_rows"]), Decimal("0.00")
    )
    assert snap1["tx_count"] == snap0["tx_count"] + snap0["due_count"]
    assert snap1["balance_sum"] == snap0["balance_sum"] - expected_amount

    ids = [r["recurring_id"] for r in snap0["due_rows"]]
    after_rows = fetch_all(
        "SELECT recurring_id, next_date FROM RecurringPayments "
        "WHERE recurring_id = ANY(%(ids)s)",
        {"ids": ids},
    )
    after_by_id = {r["recurring_id"]: r["next_date"] for r in after_rows}
    for row in snap0["due_rows"]:
        expected_next = advance_date(row["next_date"], row["frequency"])
        assert after_by_id[row["recurring_id"]] == expected_next, (
            f"recurring_id={row['recurring_id']} ({row['frequency']}): "
            f"expected {expected_next}, got {after_by_id[row['recurring_id']]}"
        )
    pass_line(
        "Q-07 single pass: tx count, balance sum, and next_date exact"
    )

    catchup = process_due_payments(dry_run=False, catch_up=True)
    snap2 = snapshot_db_state()
    assert snap2["due_count"] == 0
    assert snap2["tx_count"] == (
        snap1["tx_count"] + catchup["processed_payments"]
    )
    assert snap2["balance_sum"] == (
        snap1["balance_sum"] - catchup["total_amount"]
    )
    pass_line(
        "Q-07 catch-up: 0 due recurring payments remain for active users"
    )


def main():
    """Run all Semih Tutus Milestone 3 verification tests."""
    fixtures = discover_fixtures()
    test_auth_and_csrf(fixtures)
    test_spending_limits_and_q08(fixtures)
    test_recurring_payments_crud(fixtures)
    test_q07_job_atomicity(fixtures)
    print("ALL SEMIH M3 TESTS PASSED.")


if __name__ == "__main__":
    main()
