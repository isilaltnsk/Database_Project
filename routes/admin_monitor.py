"""Admin pages (Ahmet Selim Sahinturk: FR-10, Q-06).

/admin/transactions  read-only monitor of all transactions (Q-06)
/admin/categories    create, rename and delete the default categories

Admins never change users' transactions: this module has no INSERT, UPDATE
or DELETE on Transactions.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, redirect, render_template,
                   request, url_for)

from auth import admin_required
from db import execute, fetch_all, fetch_one, read_query

bp = Blueprint("admin_monitor", __name__, url_prefix="/admin")

PER_PAGE = 25
MAX_PAGE = 100000  # keeps OFFSET far below the BIGINT limit
MAX_AMOUNT = Decimal("9999999999.99")  # NUMERIC(12,2) upper bound

# The spending-limit pages (FR-08) recognise income categories by these
# names, so renaming them would offer them as expense limits.
FIXED_NAMES = ("Salary", "Freelance", "Gifts")

FILTER_FIELDS = ("date_from", "date_to", "username", "category_id",
                 "min_amount", "max_amount")


def parse_date(raw, label, errors):
    """An optional YYYY-MM-DD filter value (None = filter off)."""
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        errors.append(f"{label} is not a valid date.")
        return None


def parse_amount(raw, label, errors):
    """An optional amount filter value (None = filter off)."""
    if not raw:
        return None
    try:
        amount = Decimal(raw)
        if not amount.is_finite() or not 0 <= amount <= MAX_AMOUNT:
            raise InvalidOperation
    except InvalidOperation:
        errors.append(f"{label} is not a valid amount.")
        return None
    return amount


def parse_filters(args):
    """Turn the filter form into Q-06 parameters.

    Returns (filters, params, errors): the raw text to refill the form, the
    query parameters and the error messages.
    """
    filters = {name: args.get(name, "").strip() for name in FILTER_FIELDS}
    errors = []
    params = {
        "date_from": parse_date(filters["date_from"], "From date", errors),
        "date_to": parse_date(filters["date_to"], "To date", errors),
        "min_amount": parse_amount(filters["min_amount"], "Minimum amount",
                                   errors),
        "max_amount": parse_amount(filters["max_amount"], "Maximum amount",
                                   errors),
        "category_id": None,
        "filter_user_id": None,
    }

    if (params["date_from"] and params["date_to"]
            and params["date_from"] > params["date_to"]):
        errors.append("From date must not be after the to date.")
    if (params["min_amount"] is not None and params["max_amount"] is not None
            and params["min_amount"] > params["max_amount"]):
        errors.append("Minimum amount must not exceed the maximum amount.")

    if filters["username"]:
        user = fetch_one(
            "SELECT user_id FROM Users "
            "WHERE LOWER(username) = LOWER(%(username)s)",
            {"username": filters["username"]},
        )
        if user:
            params["filter_user_id"] = user["user_id"]
        else:
            errors.append("No user with that username.")

    return filters, params, errors


def filter_categories():
    """All categories for the filter list, custom ones with their owner."""
    return fetch_all(
        "SELECT c.category_id, c.name, u.username "
        "FROM Categories c LEFT JOIN Users u ON u.user_id = c.user_id "
        "ORDER BY c.is_default DESC, c.name, u.username"
    )


@bp.route("/transactions")
@admin_required
def transactions_page():
    """Q-06: every transaction, filtered and paged (read-only)."""
    filters, params, errors = parse_filters(request.args)
    categories = filter_categories()
    if filters["category_id"]:
        chosen = [c["category_id"] for c in categories
                  if str(c["category_id"]) == filters["category_id"]]
        if chosen:
            params["category_id"] = chosen[0]
        else:
            errors.append("Choose a valid category.")

    page = min(max(request.args.get("page", 1, type=int), 1), MAX_PAGE)
    rows = []
    if not errors:
        rows = fetch_all(
            read_query("q06_admin_transaction_monitor"),
            # one extra row tells us whether a next page exists
            dict(params, limit=PER_PAGE + 1, offset=(page - 1) * PER_PAGE),
        )
    active = {name: value for name, value in filters.items() if value}
    return render_template(
        "admin/transactions.html", transactions=rows[:PER_PAGE],
        has_next=len(rows) > PER_PAGE, page=page, filters=filters,
        active=active, categories=categories, errors=errors,
    )


def default_categories():
    """Default categories with the number of rows that use each one."""
    return fetch_all(
        """
        SELECT c.category_id, c.name,
               (SELECT COUNT(*) FROM Transactions t
                WHERE t.category_id = c.category_id) AS transactions,
               (SELECT COUNT(*) FROM RecurringPayments rp
                WHERE rp.category_id = c.category_id) AS recurring,
               (SELECT COUNT(*) FROM SpendingLimits sl
                WHERE sl.category_id = c.category_id) AS limits
        FROM Categories c
        WHERE c.is_default
        ORDER BY c.name
        """
    )


def parse_name(form):
    """Validate a category name. Returns (name, errors)."""
    name = form.get("name", "").strip()
    if not name or len(name) > 50:
        return name, ["Category name is required (max 50 characters)."]
    return name, []


@bp.route("/categories", methods=["GET", "POST"])
@admin_required
def categories_page():
    """List the default categories and add a new one (FR-10)."""
    name, errors = "", []
    if request.method == "POST":
        name, errors = parse_name(request.form)
        if not errors:
            try:
                execute(
                    "INSERT INTO Categories (name, is_default, user_id) "
                    "VALUES (%(name)s, TRUE, NULL)",
                    {"name": name},
                )
            except psycopg2.errors.UniqueViolation:
                errors.append("A default category with that name exists.")
            else:
                flash("Default category added.", "success")
                return redirect(url_for("admin_monitor.categories_page"))
    return render_template("admin/categories.html", name=name,
                           categories=default_categories(), errors=errors,
                           fixed_names=FIXED_NAMES)


@bp.route("/categories/<int:category_id>/edit", methods=["GET", "POST"])
@admin_required
def edit_category(category_id):
    """Rename a default category; custom categories give a 404."""
    category = fetch_one(
        "SELECT category_id, name FROM Categories "
        "WHERE category_id = %(category_id)s AND is_default",
        {"category_id": category_id},
    )
    if category is None:
        abort(404)
    if category["name"] in FIXED_NAMES:
        flash("This income category is used by the spending-limit rules "
              "and cannot be renamed.", "error")
        return redirect(url_for("admin_monitor.categories_page"))

    name, errors = category["name"], []
    if request.method == "POST":
        name, errors = parse_name(request.form)
        if not errors:
            try:
                execute(
                    "UPDATE Categories SET name = %(name)s "
                    "WHERE category_id = %(category_id)s AND is_default",
                    {"name": name, "category_id": category_id},
                )
            except psycopg2.errors.UniqueViolation:
                errors.append("A default category with that name exists.")
            else:
                flash("Default category renamed.", "success")
                return redirect(url_for("admin_monitor.categories_page"))
    return render_template("admin/category_form.html", category=category,
                           name=name, errors=errors)


@bp.route("/categories/<int:category_id>/delete", methods=["POST"])
@admin_required
def delete_category(category_id):
    """Delete a default category only when nothing uses it.

    SpendingLimits would be deleted by its ON DELETE CASCADE, so it is
    checked here too: no budget may lose a limit silently.
    """
    try:
        rows = execute(
            """
            DELETE FROM Categories c
            WHERE c.category_id = %(category_id)s
              AND c.is_default
              AND NOT EXISTS (SELECT 1 FROM Transactions t
                              WHERE t.category_id = c.category_id)
              AND NOT EXISTS (SELECT 1 FROM RecurringPayments rp
                              WHERE rp.category_id = c.category_id)
              AND NOT EXISTS (SELECT 1 FROM SpendingLimits sl
                              WHERE sl.category_id = c.category_id)
            RETURNING c.category_id
            """,
            {"category_id": category_id},
        )
    except psycopg2.errors.ForeignKeyViolation:
        rows = []  # a row started using it at the same moment
    if rows:
        flash("Default category deleted.", "success")
    else:
        flash("This category is in use or is not a default category, so it "
              "was not deleted.", "error")
    return redirect(url_for("admin_monitor.categories_page"))
