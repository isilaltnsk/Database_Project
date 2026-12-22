"""CommonCents - Flask application entry point."""
import importlib
import math
import os
import secrets
from datetime import date, timedelta
from pathlib import Path

import click
from flask import Flask, abort, jsonify, redirect, request

import admin_users
import auth
import budgets
import contributions
import dashboard
import recurring
import run_recurring_job
import spending_limits
import transactions
from auth import admin_required, home_url
from db import fetch_all

app = Flask(__name__)

# NFR-01: session and cookie security.
# Without SECRET_KEY in .env a random key is used, so a known default key
# can never be used to forge session cookies (sessions end on restart).
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY") or secrets.token_hex(32)
if not os.getenv("SECRET_KEY"):
    print("WARNING: SECRET_KEY is not set in .env - using a random key.")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,   # JavaScript cannot read the cookie
    SESSION_COOKIE_SAMESITE="Lax",  # not sent with cross-site POSTs
    # only over HTTPS when deployed (COOKIE_SECURE=1); off for localhost
    SESSION_COOKIE_SECURE=os.getenv("COOKIE_SECURE") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=2),  # idle logout
    MAX_CONTENT_LENGTH=1024 * 1024,  # reject request bodies over 1 MB
)

# Inline styles (progress bars) and the inline confirm() dialogs are the
# only inline code; everything else must come from this server.
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "frame-ancestors 'none'; form-action 'self'; base-uri 'self'")


@app.after_request
def security_headers(response):
    """NFR-01: browser-side protections on every response."""
    response.headers.setdefault("Content-Security-Policy", CSP)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if request.endpoint and request.endpoint != "static":
        # pages show personal financial data: never cache them
        response.headers.setdefault("Cache-Control", "no-store")
    return response


# Pages of each member live in their own module (blueprint).
app.register_blueprint(auth.bp)
app.register_blueprint(dashboard.bp)
app.register_blueprint(budgets.bp)
app.register_blueprint(contributions.bp)
app.register_blueprint(spending_limits.bp)
app.register_blueprint(recurring.bp)
app.register_blueprint(admin_users.bp)
app.register_blueprint(transactions.bp)

# Pages of other members are registered when their module exists, so the
# app keeps starting while they are still being pushed (add names here).
OPTIONAL_PAGES = ("routes.accounts",)
for _name in OPTIONAL_PAGES:
    try:
        app.register_blueprint(importlib.import_module(_name).bp)
    except ModuleNotFoundError as exc:
        if exc.name not in (_name, _name.split(".")[0]):
            raise  # a real missing dependency inside the module


@app.context_processor
def page_flags():
    return {"has_accounts": "accounts" in app.blueprints,
            "blueprints": app.blueprints}


QUERY_DIR = Path(__file__).parent / "queries"
# Read-only queries that /queries/<name> may run (allowlist, no paths).
# Q-07 changes data, so it only runs from the Admin job page or the CLI.
READ_QUERIES = {p.stem for p in QUERY_DIR.glob("q*.sql")} - {
    "q07_due_recurring_payments"}


MAX_INT = 2_147_483_647
MAX_AMOUNT = 9_999_999_999.99


def clamp(value, low, high):
    """Keep a number from the URL inside a safe range (no HTTP 500)."""
    return min(max(value, low), high)


def opt_int(args, name):
    """Optional positive 32-bit int from the URL (None if absent)."""
    val = args.get(name, type=int)
    return clamp(val, 1, MAX_INT) if val is not None else None


def opt_amount(args, name):
    """Optional finite non-negative amount from the URL."""
    val = args.get(name, type=float)
    if val is None or not math.isfinite(val):
        return None
    return clamp(val, 0.0, MAX_AMOUNT)


def run_query_file(name, params):
    """Execute one planned complex query (queries/<name>.sql) via Flask."""
    if name not in READ_QUERIES:
        abort(404)
    return fetch_all((QUERY_DIR / f"{name}.sql").read_text(encoding="utf-8"),
                     params)


@app.route("/")
def index():
    return redirect(home_url())


@app.route("/db-check")
@admin_required
def db_check():
    """Raw SQL #1: proves the database connection works."""
    rows = fetch_all("SELECT version() AS version, NOW() AS server_time")
    return jsonify(
        version=rows[0]["version"], server_time=str(rows[0]["server_time"])
    )


@app.route("/users")
@admin_required
def users():
    """Raw SQL #2: list active users (parametrized, paginated)."""
    limit = clamp(request.args.get("limit", 10, type=int), 1, 200)
    rows = fetch_all(
        "SELECT user_id, username, email, role FROM Users "
        "WHERE is_active = %(active)s ORDER BY user_id LIMIT %(limit)s",
        {"active": True, "limit": limit},
    )
    return jsonify(rows)


@app.route("/stats")
@admin_required
def stats():
    """Raw SQL #3: row counts of all tables (used for the NFR-05 check)."""
    sql = """
        SELECT 'Users' AS table_name, COUNT(*) AS rows FROM Users
        UNION ALL SELECT 'Accounts', COUNT(*) FROM Accounts
        UNION ALL SELECT 'Categories', COUNT(*) FROM Categories
        UNION ALL SELECT 'Transactions', COUNT(*) FROM Transactions
        UNION ALL SELECT 'SharedBudgets', COUNT(*) FROM SharedBudgets
        UNION ALL SELECT 'BudgetMembers', COUNT(*) FROM BudgetMembers
        UNION ALL SELECT 'SpendingLimits', COUNT(*) FROM SpendingLimits
        UNION ALL SELECT 'Contributions', COUNT(*) FROM Contributions
        UNION ALL SELECT 'FinancialGoals', COUNT(*) FROM FinancialGoals
        UNION ALL SELECT 'RecurringPayments', COUNT(*) FROM RecurringPayments
    """
    return jsonify(fetch_all(sql))


def url_date(name, default):
    """A YYYY-MM-DD date from the URL; an invalid value uses the default."""
    try:
        return date.fromisoformat(request.args.get(name, ""))
    except ValueError:
        return default


def query_params():
    """Collect the parameters the planned queries use (from the URL)."""
    args = request.args
    return {
        "user_id": clamp(args.get("user_id", 2, type=int), 1, MAX_INT),
        "budget_id": clamp(args.get("budget_id", 1, type=int), 1, MAX_INT),
        "date_from": url_date("date_from", date(date.today().year, 1, 1)),
        "date_to": url_date("date_to", date.today()),
        "min_tx": clamp(args.get("min_tx", 0, type=int), 0, 10_000_000),
        "limit": clamp(args.get("limit", 20, type=int), 1, 200),
        "offset": clamp(args.get("offset", 0, type=int), 0, 1_000_000),
        "filter_user_id": opt_int(args, "filter_user_id"),
        "category_id": opt_int(args, "category_id"),
        "min_amount": opt_amount(args, "min_amount"),
        "max_amount": opt_amount(args, "max_amount"),
    }


@app.route("/queries/<name>")
@admin_required
def planned_query(name):
    """Run a planned query, e.g. /queries/q03_monthly_income_expense."""
    return jsonify(run_query_file(name, query_params()))


@app.cli.command("run-recurring")
@click.option("--dry-run", is_flag=True, help="Preview without committing.")
@click.option("--catch-up", is_flag=True, help="Process missed periods.")
def run_recurring_cli(dry_run, catch_up):
    """Run the daily Q-07 recurring payments job (FR-07)."""
    summary = run_recurring_job.process_due_payments(
        dry_run=dry_run, catch_up=catch_up
    )
    mode = "Dry run" if summary["dry_run"] else "Committed"
    click.echo(
        f"{mode}: processed {summary['processed_payments']} payment(s) "
        f"totaling {summary['total_amount']:.2f} across "
        f"{summary['updated_accounts']} account(s) "
        f"({summary['passes']} pass(es))."
    )


if __name__ == "__main__":
    # the interactive debugger only when asked for (FLASK_DEBUG=1 in .env)
    app.run(debug=os.getenv("FLASK_DEBUG") == "1")
