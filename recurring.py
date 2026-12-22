"""Recurring payments pages and admin Q-07 job panel (Semih Tutus: FR-07).

Users schedule, edit, and cancel recurring payments on their own accounts
using default or personal categories. Admins can preview due recurring
payments and trigger the committed Q-07 daily job from the admin panel.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

from auth import admin_required
from db import execute, fetch_all, fetch_one
from run_recurring_job import process_due_payments
from transactions import usable_categories, user_accounts

bp = Blueprint("recurring", __name__, url_prefix="/recurring")

FREQUENCIES = ("daily", "weekly", "monthly", "yearly")
MAX_AMOUNT = Decimal("9999999999.99")

LIST_RECURRING_SQL = (
    "SELECT rp.recurring_id, rp.account_id, rp.category_id, rp.name, "
    "rp.amount, rp.frequency, rp.next_date, "
    "a.name AS account, c.name AS category, "
    "(rp.next_date <= CURRENT_DATE) AS is_due "
    "FROM RecurringPayments rp "
    "JOIN Accounts a ON a.account_id = rp.account_id "
    "JOIN Categories c ON c.category_id = rp.category_id "
    "WHERE a.user_id = %(user_id)s "
    "ORDER BY rp.next_date, rp.recurring_id"
)

INSERT_RECURRING_SQL = (
    "INSERT INTO RecurringPayments "
    "(account_id, category_id, name, amount, frequency, next_date) "
    "SELECT a.account_id, c.category_id, %(name)s, %(amount)s, "
    "%(frequency)s, %(next_date)s "
    "FROM Accounts a "
    "JOIN Categories c ON c.category_id = %(category_id)s "
    "WHERE a.account_id = %(account_id)s "
    "AND a.user_id = %(user_id)s "
    "AND (c.is_default OR c.user_id = %(user_id)s) "
    "RETURNING recurring_id"
)

UPDATE_RECURRING_SQL = (
    "UPDATE RecurringPayments rp "
    "SET account_id = %(account_id)s,"
    " category_id = %(category_id)s,"
    " name = %(name)s,"
    " amount = %(amount)s,"
    " frequency = %(frequency)s,"
    " next_date = %(next_date)s "
    "FROM Accounts a "
    "WHERE rp.recurring_id = %(recurring_id)s"
    " AND a.account_id = rp.account_id"
    " AND a.user_id = %(user_id)s"
    " AND EXISTS ("
    "  SELECT 1 FROM Accounts na"
    "  WHERE na.account_id = %(account_id)s"
    "   AND na.user_id = %(user_id)s"
    " )"
    " AND EXISTS ("
    "  SELECT 1 FROM Categories c"
    "  WHERE c.category_id = %(category_id)s"
    "   AND (c.is_default OR c.user_id = %(user_id)s)"
    " ) "
    "RETURNING rp.recurring_id"
)

DELETE_RECURRING_SQL = (
    "DELETE FROM RecurringPayments rp "
    "USING Accounts a "
    "WHERE rp.recurring_id = %(recurring_id)s "
    "AND a.account_id = rp.account_id "
    "AND a.user_id = %(user_id)s "
    "RETURNING rp.recurring_id"
)

ADMIN_DUE_PREVIEW_SQL = (
    "SELECT rp.recurring_id, u.username, a.name AS account_name, "
    "c.name AS category_name, rp.name, rp.amount, rp.frequency, rp.next_date "
    "FROM RecurringPayments rp "
    "JOIN Accounts a ON a.account_id = rp.account_id "
    "JOIN Users u ON u.user_id = a.user_id "
    "JOIN Categories c ON c.category_id = rp.category_id "
    "WHERE rp.next_date <= CURRENT_DATE "
    "AND u.is_active = TRUE "
    "ORDER BY rp.next_date, rp.recurring_id"
)


def require_regular_user():
    """Block Admin accounts from regular-user recurring payment routes."""
    if g.user["role"] == "Admin":
        abort(403)


def parse_recurring_form(form, accounts, categories):
    """Validate recurring payment form input. Returns (values, errors)."""
    values = {
        "name": form.get("name", "").strip(),
        "account_id": form.get("account_id", "").strip(),
        "category_id": form.get("category_id", "").strip(),
        "amount": form.get("amount", "").strip(),
        "frequency": form.get("frequency", "").strip(),
        "next_date": form.get("next_date", "").strip(),
    }
    errors = []
    if not values["name"] or len(values["name"]) > 100:
        errors.append("Name is required (max 100 characters).")
    account_ids = {str(a["account_id"]) for a in accounts}
    category_ids = {str(c["category_id"]) for c in categories}
    if values["account_id"] not in account_ids:
        errors.append("Choose one of your own accounts.")
    if values["category_id"] not in category_ids:
        errors.append("Choose a valid category.")
    try:
        amount = Decimal(values["amount"])
        if (not amount.is_finite() or amount <= 0 or amount > MAX_AMOUNT
                or amount.as_tuple().exponent < -2):
            raise InvalidOperation
    except InvalidOperation:
        errors.append("Amount must be a positive value with at most "
                      "2 decimals.")
    if values["frequency"] not in FREQUENCIES:
        errors.append("Frequency must be daily, weekly, monthly, or yearly.")
    try:
        date.fromisoformat(values["next_date"])
    except ValueError:
        errors.append("Enter a valid next date.")
    return values, errors


@bp.route("/")
def list_recurring():
    """List the logged-in user's scheduled recurring payments."""
    require_regular_user()
    user_id = g.user["user_id"]
    rows = fetch_all(LIST_RECURRING_SQL, {"user_id": user_id})
    return render_template(
        "recurring/list.html",
        payments=rows,
        total_count=len(rows),
        due_count=sum(1 for row in rows if row["is_due"]),
        user_has_accounts=bool(user_accounts(user_id)),
    )


@bp.route("/new", methods=["GET", "POST"])
def new_recurring():
    """Schedule a new recurring payment for the logged-in user."""
    require_regular_user()
    user_id = g.user["user_id"]
    accounts = user_accounts(user_id)
    categories = usable_categories(user_id)
    values, errors = {}, []
    if request.method == "POST":
        values, errors = parse_recurring_form(
            request.form, accounts, categories
        )
        if not errors:
            try:
                rows = execute(
                    INSERT_RECURRING_SQL,
                    {
                        "user_id": user_id,
                        "account_id": int(values["account_id"]),
                        "category_id": int(values["category_id"]),
                        "name": values["name"],
                        "amount": values["amount"],
                        "frequency": values["frequency"],
                        "next_date": values["next_date"],
                    },
                )
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if rows:
                    flash("Recurring payment scheduled.", "success")
                    return redirect(url_for("recurring.list_recurring"))
                errors.append("That account or category is not available.")
    status = 400 if (request.method == "POST" and errors) else 200
    return (
        render_template(
            "recurring/form.html",
            item=None,
            accounts=accounts,
            categories=categories,
            frequencies=FREQUENCIES,
            values=values,
            errors=errors,
            today=date.today().isoformat(),
        ),
        status,
    )


@bp.route("/<int:recurring_id>/edit", methods=["GET", "POST"])
def edit_recurring(recurring_id):
    """Edit one of the logged-in user's recurring payments."""
    require_regular_user()
    user_id = g.user["user_id"]
    item = fetch_one(
        "SELECT rp.recurring_id, rp.account_id, rp.category_id, rp.name, "
        "rp.amount, rp.frequency, rp.next_date "
        "FROM RecurringPayments rp "
        "JOIN Accounts a ON a.account_id = rp.account_id "
        "WHERE rp.recurring_id = %(recurring_id)s AND a.user_id = %(user_id)s",
        {"recurring_id": recurring_id, "user_id": user_id},
    )
    if item is None:
        abort(404)

    accounts = user_accounts(user_id)
    categories = usable_categories(user_id)
    values = {
        "name": item["name"],
        "account_id": str(item["account_id"]),
        "category_id": str(item["category_id"]),
        "amount": str(item["amount"]),
        "frequency": item["frequency"],
        "next_date": item["next_date"].isoformat(),
    }
    errors = []
    if request.method == "POST":
        values, errors = parse_recurring_form(
            request.form, accounts, categories
        )
        if not errors:
            try:
                rows = execute(
                    UPDATE_RECURRING_SQL,
                    {
                        "recurring_id": recurring_id,
                        "user_id": user_id,
                        "account_id": int(values["account_id"]),
                        "category_id": int(values["category_id"]),
                        "name": values["name"],
                        "amount": values["amount"],
                        "frequency": values["frequency"],
                        "next_date": values["next_date"],
                    },
                )
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if rows:
                    flash("Recurring payment updated.", "success")
                    return redirect(url_for("recurring.list_recurring"))
                errors.append("That account or category is not available.")

    status = 400 if (request.method == "POST" and errors) else 200
    return (
        render_template(
            "recurring/form.html",
            item=item,
            accounts=accounts,
            categories=categories,
            frequencies=FREQUENCIES,
            values=values,
            errors=errors,
            today=date.today().isoformat(),
        ),
        status,
    )


@bp.route("/<int:recurring_id>/delete", methods=["POST"])
def delete_recurring(recurring_id):
    """Cancel and delete an owned recurring payment."""
    require_regular_user()
    rows = execute(
        DELETE_RECURRING_SQL,
        {"recurring_id": recurring_id, "user_id": g.user["user_id"]},
    )
    if not rows:
        abort(404)
    flash("Recurring payment deleted.", "success")
    return redirect(url_for("recurring.list_recurring"))


@bp.route("/admin/job")
@admin_required
def job_panel():
    """Admin preview panel for due recurring payments (FR-07 / Q-07)."""
    due_payments = fetch_all(ADMIN_DUE_PREVIEW_SQL)
    due_total = sum(
        (row["amount"] for row in due_payments), Decimal("0.00")
    )
    return render_template(
        "recurring/admin_job.html",
        due_payments=due_payments,
        due_count=len(due_payments),
        due_total=due_total,
    )


@bp.route("/admin/run", methods=["POST"])
@admin_required
def run_due_job():
    """Execute the committed Q-07 due recurring payments job from admin UI."""
    catch_up = bool(request.form.get("catch_up"))
    result = process_due_payments(dry_run=False, catch_up=catch_up)
    if result["processed_payments"] == 0:
        flash("No recurring payments are currently due.", "success")
    else:
        flash(
            "Processed %d due payment(s) totaling %.2f across %d account(s)."
            % (
                result["processed_payments"],
                result["total_amount"],
                result["updated_accounts"],
            ),
            "success",
        )
    return redirect(url_for("recurring.job_panel"))
