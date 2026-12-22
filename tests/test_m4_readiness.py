"""Milestone 4 readiness verification suite for CommonCents.

Standalone runnable script against live PostgreSQL (configured via .env):
    python tests/test_m4_readiness.py

Verifies:
1. Static compliance (zero sqlite3 / ORM imports in root and routes/).
2. NFR-01 security headers and session cookie flags (HttpOnly, SameSite=Lax).
3. Authentication redirects (302 -> /login) and CSRF enforcement (400).
4. Role isolation (Admin vs Regular) plus non-blocking [WARN - TEAM] probes
   for teammates' open M4 gaps that turn into [PASS] once pushed.
5. Execution of all 10 complex raw SQL queries (Q-01..Q-10), rolling back
   Q-07 so the database stays unmodified.
"""
import ast
import re
import sys
from decimal import Decimal
from pathlib import Path

import psycopg2.extras

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app import app  # noqa: E402
from db import fetch_all, fetch_one, get_connection, read_query  # noqa: E402

SAMPLE_PASSWORD = "Password123!"
CSRF_RE = re.compile(r'<input[^>]*name="csrf_token"[^>]*value="([^"]+)"')

FORBIDDEN_IMPORT_ROOTS = {
    "sqlite3",
    "sqlalchemy",
    "flask_sqlalchemy",
    "peewee",
    "django",
    "sqlmodel",
    "tortoise",
    "pony",
    "orm",
}

COUNTS = {"passed": 0, "warnings": 0}


def log_pass(msg):
    """Record and print a passing check."""
    COUNTS["passed"] += 1
    print(f"[PASS] {msg}")


def log_team_warn(msg):
    """Record and print a non-blocking teammate M4 gap warning."""
    COUNTS["warnings"] += 1
    print(f"[WARN - TEAM] {msg}")


def extract_csrf(html):
    """Return the hidden CSRF token from an HTML page."""
    match = CSRF_RE.search(html)
    assert match, "Expected csrf_token hidden input in HTML response."
    return match.group(1)


def login_client(identifier, password=SAMPLE_PASSWORD):
    """Return (client, csrf_token, login_post_response) for a sample user."""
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
    return client, extract_csrf(profile_resp.get_data(as_text=True)), post_resp


def discover_fixtures():
    """Discover real active regular user, budget, and admin from PostgreSQL."""
    member = fetch_one(
        "SELECT bm.budget_id, u.user_id, u.username "
        "FROM BudgetMembers bm "
        "JOIN Users u ON u.user_id = bm.user_id "
        "WHERE bm.is_active AND u.is_active AND u.role = 'User' "
        "ORDER BY bm.budget_id, u.user_id LIMIT 1"
    )
    assert member is not None, (
        "Expected an active regular user belonging to a shared budget."
    )

    admin = fetch_one(
        "SELECT user_id, username FROM Users "
        "WHERE role = 'Admin' AND is_active "
        "ORDER BY user_id LIMIT 1"
    )
    assert admin is not None, "Expected an active Admin user."

    return {
        "user_id": member["user_id"],
        "username": member["username"],
        "budget_id": member["budget_id"],
        "admin_id": admin["user_id"],
        "admin_username": admin["username"],
    }


def check_static_compliance():
    """Assert zero sqlite3 or ORM imports across root and routes/ .py files."""
    py_files = sorted(REPO_ROOT.glob("*.py"))
    routes_dir = REPO_ROOT / "routes"
    if routes_dir.is_dir():
        py_files.extend(sorted(routes_dir.glob("*.py")))

    assert py_files, "Expected Python source files in repository root."

    violations = []
    for path in py_files:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0].lower()
                    if root in FORBIDDEN_IMPORT_ROOTS or "orm" in root:
                        violations.append(
                            f"{path.relative_to(REPO_ROOT)}:{node.lineno} "
                            f"imports {alias.name}"
                        )
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0].lower()
                if root in FORBIDDEN_IMPORT_ROOTS or "orm" in root:
                    violations.append(
                        f"{path.relative_to(REPO_ROOT)}:{node.lineno} "
                        f"imports from {node.module}"
                    )

    assert not violations, (
        "Forbidden SQLite/ORM imports detected:\n" + "\n".join(violations)
    )
    log_pass(
        f"Static compliance: {len(py_files)} root & routes/ .py files "
        "scanned, 0 SQLite/ORM imports"
    )


def assert_security_headers(resp, label):
    """Assert all NFR-01 browser security headers on an HTML response."""
    csp = resp.headers.get("Content-Security-Policy", "")
    assert "default-src 'self'" in csp and "frame-ancestors 'none'" in csp, (
        f"{label}: invalid or missing Content-Security-Policy ({csp!r})"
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
    cache_ctrl = resp.headers.get("Cache-Control", "")
    assert "no-store" in cache_ctrl, (
        f"{label}: expected Cache-Control: no-store (got {cache_ctrl!r})"
    )


def check_security_headers_and_cookies(fx):
    """Verify NFR-01 security headers and session cookie attributes."""
    anon = app.test_client()
    login_resp = anon.get("/login")
    assert login_resp.status_code == 200
    assert_security_headers(login_resp, "GET /login")

    reg_client, _, login_post = login_client(fx["username"])
    admin_client, _, _ = login_client(fx["admin_username"])

    cookies = (
        login_resp.headers.getlist("Set-Cookie")
        + login_post.headers.getlist("Set-Cookie")
    )
    session_cookies = [c for c in cookies if c.startswith("session=")]
    assert session_cookies, "Expected session Set-Cookie header on login."
    for raw_cookie in session_cookies:
        lower = raw_cookie.lower()
        assert "httponly" in lower, (
            f"Session cookie missing HttpOnly: {raw_cookie}"
        )
        assert "samesite=lax" in lower, (
            f"Session cookie missing SameSite=Lax: {raw_cookie}"
        )
    log_pass("NFR-01 cookies: session cookie sets HttpOnly and SameSite=Lax")

    budget_id = fx["budget_id"]
    routes_to_check = [
        (reg_client, "/budgets/"),
        (reg_client, f"/budgets/{budget_id}/spending-limits"),
        (reg_client, "/recurring/"),
        (admin_client, "/admin/users"),
    ]
    for client, path in routes_to_check:
        resp = client.get(path)
        assert resp.status_code == 200, (
            f"GET {path} returned {resp.status_code}"
        )
        assert_security_headers(resp, f"GET {path}")

    log_pass(
        "NFR-01 headers: CSP, nosniff, DENY, same-origin, no-store "
        "verified on /login, /budgets/, spending-limits, /recurring/, "
        "/admin/users"
    )
    return reg_client, admin_client


def check_auth_and_csrf(fx, reg_client):
    """Verify anonymous redirects (302 -> /login) and missing-CSRF 400."""
    anon = app.test_client()
    protected_routes = [
        "/budgets/",
        "/transactions",
        "/reports",
        "/categories",
        "/accounts/",
        "/recurring/",
        "/admin/users",
        "/recurring/admin/job",
    ]
    for path in protected_routes:
        resp = anon.get(path, follow_redirects=False)
        loc = resp.headers.get("Location", "")
        assert resp.status_code == 302 and "/login" in loc, (
            f"Anonymous GET {path} expected 302 -> /login, "
            f"got {resp.status_code} (Location={loc!r})"
        )
    log_pass(
        f"Auth redirects: all {len(protected_routes)} protected routes "
        "redirect anonymous GET 302 -> /login"
    )

    csrf_targets = [
        ("/recurring/new", {"name": "No CSRF"}),
        (
            f"/budgets/{fx['budget_id']}/spending-limits",
            {"category_id": "4", "max_amount": "100.00"},
        ),
        ("/transactions/new", {"amount": "10.00"}),
    ]
    for path, payload in csrf_targets:
        resp = reg_client.post(path, data=payload, follow_redirects=False)
        assert resp.status_code == 400, (
            f"POST {path} without CSRF expected 400, got {resp.status_code}"
        )
    log_pass(
        "CSRF enforcement: logged-in POST without csrf_token returns 400"
    )


def check_role_isolation(fx, reg_client, admin_client):
    """Verify Admin vs Regular role isolation and probe open team M4 gaps."""
    budget_id = fx["budget_id"]
    admin_blocked = [
        "/budgets/",
        "/transactions",
        "/recurring/",
        f"/budgets/{budget_id}/spending-limits",
    ]
    for path in admin_blocked:
        resp = admin_client.get(path, follow_redirects=False)
        assert resp.status_code == 403, (
            f"Admin GET {path} expected 403, got {resp.status_code}"
        )
    log_pass(
        "Role isolation: Admin blocked (403) on /budgets/, /transactions, "
        "/recurring/, and spending-limits"
    )

    user_blocked = [
        "/admin/users",
        "/recurring/admin/job",
        "/db-check",
        "/stats",
        "/queries/q01_my_shared_budgets",
    ]
    for path in user_blocked:
        resp = reg_client.get(path, follow_redirects=False)
        assert resp.status_code == 403, (
            f"Regular GET {path} expected 403, got {resp.status_code}"
        )
    log_pass(
        "Role isolation: Regular user blocked (403) on /admin/users, "
        "/recurring/admin/job, /db-check, /stats, /queries/*"
    )

    # Probe known teammates' open M4 gaps as [WARN - TEAM] until pushed.
    acc_resp = admin_client.get("/accounts/", follow_redirects=False)
    if acc_resp.status_code == 403:
        log_pass("Role isolation (team): Admin blocked (403) on /accounts/")
    else:
        log_team_warn(
            f"Admin GET /accounts/ returned {acc_resp.status_code} "
            "(expected 403 once routes/accounts.py adds Admin guard)"
        )

    goals_resp = reg_client.get("/goals", follow_redirects=True)
    if goals_resp.status_code == 200:
        log_pass("Team route: /goals responds 200 for regular user (FR-06)")
    else:
        log_team_warn(
            f"GET /goals returned {goals_resp.status_code} "
            "(FR-06 financial goals UI not yet merged)"
        )

    admin_tx_resp = admin_client.get(
        "/admin/transactions", follow_redirects=False
    )
    if admin_tx_resp.status_code == 200:
        reg_tx_resp = reg_client.get(
            "/admin/transactions", follow_redirects=False
        )
        assert reg_tx_resp.status_code == 403, (
            "Regular GET /admin/transactions expected 403, "
            f"got {reg_tx_resp.status_code}"
        )
        log_pass(
            "Team route: /admin/transactions responds 200 for Admin and "
            "403 for Regular user (FR-10 / Q-06)"
        )
    else:
        log_team_warn(
            f"Admin GET /admin/transactions returned "
            f"{admin_tx_resp.status_code} "
            "(FR-10 / Q-06 admin transaction monitor UI not yet merged)"
        )


def check_all_ten_queries(fx):
    """Execute Q-01..Q-10 against live PostgreSQL; roll back Q-07."""
    read_queries = [
        ("q01_my_shared_budgets", {"user_id": fx["user_id"]}),
        ("q02_admin_user_activity", {"min_tx": 0, "limit": 20, "offset": 0}),
        (
            "q03_monthly_income_expense",
            {
                "user_id": fx["user_id"],
                "date_from": "2025-01-01",
                "date_to": "2026-12-31",
            },
        ),
        (
            "q04_spending_by_category",
            {
                "user_id": fx["user_id"],
                "date_from": "2025-01-01",
                "date_to": "2026-12-31",
            },
        ),
        ("q05_goal_progress", {"filter_user_id": fx["user_id"]}),
        (
            "q06_admin_transaction_monitor",
            {
                "date_from": None,
                "date_to": None,
                "filter_user_id": None,
                "category_id": None,
                "min_amount": None,
                "max_amount": None,
                "limit": 20,
                "offset": 0,
            },
        ),
        ("q08_categories_without_limit", {"budget_id": fx["budget_id"]}),
        ("q09_contribution_totals", {"budget_id": fx["budget_id"]}),
        ("q10_budget_vs_limit", {"budget_id": fx["budget_id"]}),
    ]

    for name, params in read_queries:
        rows = fetch_all(read_query(name), params)
        assert isinstance(rows, list), f"{name} did not return a list."
        log_pass(f"Raw SQL {name}: executed cleanly ({len(rows)} row(s))")

    # Execute Q-07 inside an explicitly rolled-back transaction.
    before_tx = int(
        fetch_one("SELECT COUNT(*) AS cnt FROM Transactions")["cnt"]
    )
    before_bal = Decimal(
        fetch_one(
            "SELECT COALESCE(SUM(balance), 0) AS total FROM Accounts"
        )["total"]
    )

    conn = get_connection()
    try:
        with conn.cursor(
            cursor_factory=psycopg2.extras.RealDictCursor
        ) as cur:
            cur.execute(read_query("q07_due_recurring_payments"))
            q07_row = dict(cur.fetchone())
        conn.rollback()
    finally:
        conn.close()

    for key in (
        "processed_payments",
        "updated_accounts",
        "rescheduled_payments",
        "total_amount",
    ):
        assert key in q07_row, f"Q-07 result missing column {key!r}"

    after_tx = int(
        fetch_one("SELECT COUNT(*) AS cnt FROM Transactions")["cnt"]
    )
    after_bal = Decimal(
        fetch_one(
            "SELECT COALESCE(SUM(balance), 0) AS total FROM Accounts"
        )["total"]
    )
    assert after_tx == before_tx and after_bal == before_bal, (
        "Q-07 rollback check failed: database state changed."
    )
    log_pass(
        "Raw SQL q07_due_recurring_payments: executed cleanly and rolled "
        f"back (dry processed={q07_row['processed_payments']})"
    )


def main():
    """Run all Milestone 4 readiness checks."""
    check_static_compliance()
    fixtures = discover_fixtures()
    reg_client, admin_client = check_security_headers_and_cookies(fixtures)
    check_auth_and_csrf(fixtures, reg_client)
    check_role_isolation(fixtures, reg_client, admin_client)
    check_all_ten_queries(fixtures)
    print(
        f"\nM4 READINESS SUMMARY: {COUNTS['passed']} passed, "
        f"{COUNTS['warnings']} team warning(s), 0 failed."
    )


if __name__ == "__main__":
    main()
