"""CommonCents - Flask application entry point (Milestone 3 skeleton)."""
import importlib
import os
from pathlib import Path

from flask import Flask, abort, jsonify, redirect, request

import admin_users
import auth
import budgets
import transactions
import contributions
from auth import admin_required, home_url
from db import fetch_all

app = Flask(__name__)
app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-only-change-me")
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

# Pages of each member live in their own module (blueprint).
app.register_blueprint(auth.bp)
app.register_blueprint(budgets.bp)
app.register_blueprint(contributions.bp)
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
    return {"has_accounts": "accounts" in app.blueprints}


QUERY_DIR = Path(__file__).parent / "queries"


def run_query_file(name, params):
    """Execute one planned complex query (queries/<name>.sql) via Flask."""
    path = QUERY_DIR / f"{name}.sql"
    if not path.is_file():
        abort(404)
    return fetch_all(path.read_text(encoding="utf-8"), params)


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
    limit = request.args.get("limit", 10, type=int)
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


def query_params():
    """Collect the parameters the planned queries use (from the URL)."""
    args = request.args
    return {
        "user_id": args.get("user_id", 2, type=int),
        "budget_id": args.get("budget_id", 1, type=int),
        "date_from": args.get("date_from", "2026-01-01"),
        "date_to": args.get("date_to", "2026-12-31"),
        "min_tx": args.get("min_tx", 0, type=int),
        "limit": args.get("limit", 20, type=int),
        "offset": args.get("offset", 0, type=int),
        "filter_user_id": args.get("filter_user_id", type=int),
        "category_id": args.get("category_id", type=int),
        "min_amount": args.get("min_amount", type=float),
        "max_amount": args.get("max_amount", type=float),
    }


@app.route("/queries/<name>")
@admin_required
def planned_query(name):
    """Run a planned query, e.g. /queries/q03_monthly_income_expense."""
    return jsonify(run_query_file(name, query_params()))


if __name__ == "__main__":
    app.run(debug=True)
