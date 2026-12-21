"""Shared budget spending limits pages (Semih Tutus: FR-08, FR-12, Q-08).

Active budget members can view configured category spending limits and
unguarded expense categories (Q-08). Only active Budget Managers can create,
edit, or delete spending limits, and limits apply only to default categories.
"""
from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

from budgets import load_budget, load_managed_budget
from db import execute, fetch_all, fetch_one, read_query

bp = Blueprint("spending_limits", __name__, url_prefix="/budgets")

MAX_LIMIT = Decimal("9999999999.99")
INCOME_DEFAULT_NAMES = ("Salary", "Freelance", "Gifts")

LIMITS_SQL = (
    "SELECT sl.limit_id,"
    " sl.category_id,"
    " c.name AS category,"
    " sl.max_amount,"
    " COALESCE(s.spent, 0) AS spent,"
    " sl.max_amount - COALESCE(s.spent, 0) AS remaining,"
    " ROUND(COALESCE(s.spent, 0) * 100 / sl.max_amount, 1) AS used_percent,"
    " CASE"
    "  WHEN COALESCE(s.spent, 0) > sl.max_amount THEN 'exceeded'"
    "  WHEN COALESCE(s.spent, 0) >= sl.max_amount * 0.8 THEN 'near limit'"
    "  ELSE 'ok'"
    " END AS status "
    "FROM SpendingLimits sl "
    "JOIN Categories c ON c.category_id = sl.category_id "
    "LEFT JOIN ("
    " SELECT t.category_id, SUM(t.amount) AS spent"
    " FROM Transactions t"
    " WHERE t.budget_id = %(budget_id)s AND t.type = 'expense'"
    " GROUP BY t.category_id"
    ") s ON s.category_id = sl.category_id "
    "WHERE sl.budget_id = %(budget_id)s "
    "ORDER BY used_percent DESC, c.name"
)

AVAILABLE_CATEGORIES_SQL = (
    "SELECT category_id, name "
    "FROM Categories c "
    "WHERE c.is_default "
    "AND c.name NOT IN ('Salary', 'Freelance', 'Gifts') "
    "AND NOT EXISTS ("
    " SELECT 1 FROM SpendingLimits sl"
    " WHERE sl.budget_id = %(budget_id)s AND sl.category_id = c.category_id"
    ") "
    "ORDER BY c.name"
)

CREATE_LIMIT_SQL = (
    "INSERT INTO SpendingLimits (budget_id, category_id, max_amount) "
    "SELECT bm.budget_id, c.category_id, %(max_amount)s "
    "FROM BudgetMembers bm "
    "JOIN Categories c ON c.category_id = %(category_id)s "
    "WHERE bm.budget_id = %(budget_id)s"
    " AND bm.user_id = %(user_id)s"
    " AND bm.role = 'Budget Manager'"
    " AND bm.is_active"
    " AND c.is_default"
    " AND c.name NOT IN ('Salary', 'Freelance', 'Gifts') "
    "RETURNING limit_id"
)

UPDATE_LIMIT_SQL = (
    "UPDATE SpendingLimits sl "
    "SET max_amount = %(max_amount)s "
    "WHERE sl.limit_id = %(limit_id)s"
    " AND sl.budget_id = %(budget_id)s"
    " AND EXISTS ("
    "  SELECT 1 FROM BudgetMembers bm"
    "  WHERE bm.budget_id = sl.budget_id"
    "   AND bm.user_id = %(user_id)s"
    "   AND bm.role = 'Budget Manager'"
    "   AND bm.is_active"
    " ) "
    "RETURNING sl.limit_id"
)

DELETE_LIMIT_SQL = (
    "DELETE FROM SpendingLimits sl "
    "WHERE sl.limit_id = %(limit_id)s"
    " AND sl.budget_id = %(budget_id)s"
    " AND EXISTS ("
    "  SELECT 1 FROM BudgetMembers bm"
    "  WHERE bm.budget_id = sl.budget_id"
    "   AND bm.user_id = %(user_id)s"
    "   AND bm.role = 'Budget Manager'"
    "   AND bm.is_active"
    " ) "
    "RETURNING sl.limit_id"
)


@bp.before_request
def users_only():
    """Admins manage users, not shared budget limits."""
    if g.user["role"] == "Admin":
        abort(403)


def parse_max_amount(raw):
    """Validate a positive NUMERIC(12,2) amount. Returns (text, errors)."""
    text = "" if raw is None else str(raw).strip()
    errors = []
    try:
        amount = Decimal(text)
        if (not amount.is_finite() or amount <= 0 or amount > MAX_LIMIT
                or amount.as_tuple().exponent < -2):
            raise InvalidOperation
    except InvalidOperation:
        errors.append("Max amount must be a positive value with at most "
                      "2 decimals.")
    return text, errors


def render_limits_page(budget, values=None, errors=None, status=200):
    """Render the spending limits and Q-08 unguarded categories page."""
    budget_id = budget["budget_id"]
    params = {"budget_id": budget_id}
    limits = fetch_all(LIMITS_SQL, params)
    unguarded = fetch_all(read_query("q08_categories_without_limit"), params)
    available_categories = fetch_all(AVAILABLE_CATEGORIES_SQL, params)

    if values is None:
        values = {}
        prefill_category = request.args.get("category_id", "").strip()
        if prefill_category:
            values["category_id"] = prefill_category

    limits_total = sum(
        (row["max_amount"] for row in limits), Decimal("0.00")
    )
    return (
        render_template(
            "limits/list.html",
            budget=budget,
            limits=limits,
            unguarded=unguarded,
            available_categories=available_categories,
            limit_count=len(limits),
            exceeded_count=sum(
                1 for row in limits if row["status"] == "exceeded"
            ),
            unguarded_count=len(unguarded),
            limits_total=limits_total,
            values=values,
            errors=errors or [],
        ),
        status,
    )


@bp.route("/<int:budget_id>/spending-limits")
def list_limits(budget_id):
    """Show configured limits and unguarded categories (Q-08)."""
    budget = load_budget(budget_id)
    return render_limits_page(budget)


@bp.route("/<int:budget_id>/spending-limits", methods=["POST"])
def create_limit(budget_id):
    """Create a category spending limit (Budget Manager only)."""
    budget = load_managed_budget(budget_id)
    raw_cat = request.form.get("category_id", "").strip()
    max_amount, errors = parse_max_amount(request.form.get("max_amount", ""))
    values = {"category_id": raw_cat, "max_amount": max_amount}
    try:
        category_id = int(raw_cat)
    except ValueError:
        category_id = None
    if category_id is None or category_id <= 0:
        errors.insert(0, "Choose a valid default category.")

    if not errors:
        try:
            rows = execute(
                CREATE_LIMIT_SQL,
                {
                    "budget_id": budget_id,
                    "user_id": g.user["user_id"],
                    "category_id": category_id,
                    "max_amount": max_amount,
                },
            )
        except psycopg2.errors.UniqueViolation:
            errors.append(
                "A spending limit already exists for this category."
            )
        except psycopg2.errors.CheckViolation:
            errors.append("The database rejected these values.")
        else:
            if rows:
                flash("Spending limit added.", "success")
                return redirect(
                    url_for("spending_limits.list_limits", budget_id=budget_id)
                )
            errors.append(
                "Only expense default categories can have spending limits."
            )

    return render_limits_page(budget, values=values, errors=errors, status=400)


@bp.route("/<int:budget_id>/spending-limits/<int:limit_id>/edit",
          methods=["GET", "POST"])
def edit_limit(budget_id, limit_id):
    """Edit an existing category spending limit (Budget Manager only)."""
    budget = load_managed_budget(budget_id)
    limit = fetch_one(
        "SELECT sl.limit_id, sl.budget_id, sl.category_id, sl.max_amount, "
        "c.name AS category "
        "FROM SpendingLimits sl "
        "JOIN Categories c ON c.category_id = sl.category_id "
        "WHERE sl.limit_id = %(limit_id)s AND sl.budget_id = %(budget_id)s",
        {"limit_id": limit_id, "budget_id": budget_id},
    )
    if limit is None:
        abort(404)

    values = {"max_amount": str(limit["max_amount"])}
    errors = []
    if request.method == "POST":
        max_amount, errors = parse_max_amount(
            request.form.get("max_amount", "")
        )
        values = {"max_amount": max_amount}
        if not errors:
            try:
                rows = execute(
                    UPDATE_LIMIT_SQL,
                    {
                        "limit_id": limit_id,
                        "budget_id": budget_id,
                        "user_id": g.user["user_id"],
                        "max_amount": max_amount,
                    },
                )
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if rows:
                    flash("Spending limit updated.", "success")
                    return redirect(
                        url_for(
                            "spending_limits.list_limits",
                            budget_id=budget_id,
                        )
                    )
                abort(404)

    status = 400 if (request.method == "POST" and errors) else 200
    return (
        render_template(
            "limits/edit.html",
            budget=budget,
            limit=limit,
            values=values,
            errors=errors,
        ),
        status,
    )


@bp.route("/<int:budget_id>/spending-limits/<int:limit_id>/delete",
          methods=["POST"])
def delete_limit(budget_id, limit_id):
    """Delete a category spending limit (Budget Manager only)."""
    load_managed_budget(budget_id)
    rows = execute(
        DELETE_LIMIT_SQL,
        {
            "limit_id": limit_id,
            "budget_id": budget_id,
            "user_id": g.user["user_id"],
        },
    )
    if rows:
        flash("Spending limit removed.", "success")
    else:
        flash("Spending limit not found.", "error")
    return redirect(
        url_for("spending_limits.list_limits", budget_id=budget_id)
    )
