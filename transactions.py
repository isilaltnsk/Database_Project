"""Transaction and category pages (Mehmet Arda Oncel: FR-03, FR-05, FR-11).

Every write to Transactions moves the owning Accounts.balance in the SAME
database statement (a data-modifying CTE), so a stored balance can never
drift away from the transaction history -- this is the atomic money handling
of FR-03. Users manage their own custom categories (FR-05) and read their
spending history through Q-03 and Q-04 (FR-11).

Auth, sessions and CSRF are enforced for the whole app in ``auth.load_user``,
so these routes only read ``g.user`` and guard every query by user_id.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

from db import execute, fetch_all, read_query

bp = Blueprint("transactions", __name__)

MAX_AMOUNT = Decimal("9999999999.99")  # NUMERIC(12,2) upper bound
PAGE_SIZE = 20

# Record a transaction and move the account balance in one atomic statement.
# The INSERT ... SELECT only matches when the account belongs to the user and
# the category is usable by them (a shared default or their own), so a forged
# account_id/category_id simply inserts nothing and the balance is untouched.
INSERT_TX_SQL = (
    "WITH new_tx AS ("
    " INSERT INTO Transactions"
    " (account_id, category_id, amount, date, type, description)"
    " SELECT a.account_id, c.category_id, %(amount)s, %(date)s,"
    " %(type)s, %(description)s"
    " FROM Accounts a"
    " JOIN Categories c ON c.category_id = %(category_id)s"
    " AND (c.is_default OR c.user_id = %(user_id)s)"
    " WHERE a.account_id = %(account_id)s AND a.user_id = %(user_id)s"
    " RETURNING account_id, amount, type)"
    "UPDATE Accounts a"
    " SET balance = a.balance"
    " + CASE WHEN new_tx.type = 'income' THEN new_tx.amount"
    " ELSE -new_tx.amount END"
    " FROM new_tx WHERE a.account_id = new_tx.account_id"
    " RETURNING a.balance"
)

# Delete a transaction and give its effect back to the balance atomically.
# Guarded to the user's own accounts; nothing happens for anyone else's row.
DELETE_TX_SQL = (
    "WITH gone AS ("
    " DELETE FROM Transactions t USING Accounts a"
    " WHERE t.transaction_id = %(transaction_id)s"
    " AND a.account_id = t.account_id AND a.user_id = %(user_id)s"
    " RETURNING t.account_id, t.amount, t.type)"
    "UPDATE Accounts a"
    " SET balance = a.balance"
    " - CASE WHEN gone.type = 'income' THEN gone.amount"
    " ELSE -gone.amount END"
    " FROM gone WHERE a.account_id = gone.account_id"
    " RETURNING a.balance"
)


@bp.before_request
def users_only():
    """Transactions and categories are personal; admins manage users."""
    if g.user["role"] == "Admin":
        abort(403)


def user_accounts(user_id):
    """The user's accounts (used to fill the form and validate input)."""
    return fetch_all(
        "SELECT account_id, name, type, balance FROM Accounts "
        "WHERE user_id = %(user_id)s ORDER BY name",
        {"user_id": user_id},
    )


def usable_categories(user_id):
    """Shared default categories plus the user's own custom ones."""
    return fetch_all(
        "SELECT category_id, name, is_default FROM Categories "
        "WHERE is_default OR user_id = %(user_id)s "
        "ORDER BY is_default DESC, name",
        {"user_id": user_id},
    )


def parse_tx_form(form, accounts, categories):
    """Validate the new-transaction form. Returns (values, errors)."""
    values = {
        "account_id": form.get("account_id", "").strip(),
        "category_id": form.get("category_id", "").strip(),
        "type": form.get("type", "").strip(),
        "amount": form.get("amount", "").strip(),
        "date": form.get("date", "").strip(),
        "description": form.get("description", "").strip(),
    }
    errors = []
    account_ids = {str(a["account_id"]) for a in accounts}
    category_ids = {str(c["category_id"]) for c in categories}
    if values["account_id"] not in account_ids:
        errors.append("Choose one of your own accounts.")
    if values["category_id"] not in category_ids:
        errors.append("Choose a valid category.")
    if values["type"] not in ("income", "expense"):
        errors.append("Type must be income or expense.")
    try:
        amount = Decimal(values["amount"])
        if (not amount.is_finite() or amount <= 0 or amount > MAX_AMOUNT
                or amount.as_tuple().exponent < -2):
            raise InvalidOperation
    except InvalidOperation:
        errors.append("Amount must be a positive value with at most "
                      "2 decimals.")
    try:
        date.fromisoformat(values["date"])
    except ValueError:
        errors.append("Enter a valid date.")
    if len(values["description"]) > 255:
        errors.append("Description is too long (max 255 characters).")
    return values, errors


@bp.route("/transactions")
def list_transactions():
    """Paginated list of the user's transactions (parametrized raw SQL)."""
    page = max(request.args.get("page", 1, type=int), 1)
    offset = (page - 1) * PAGE_SIZE
    rows = fetch_all(
        "SELECT t.transaction_id, t.date, t.type, t.amount, t.description, "
        "c.name AS category, a.name AS account "
        "FROM Transactions t "
        "JOIN Accounts a ON a.account_id = t.account_id "
        "JOIN Categories c ON c.category_id = t.category_id "
        "WHERE a.user_id = %(user_id)s "
        "ORDER BY t.date DESC, t.transaction_id DESC "
        "LIMIT %(limit)s OFFSET %(offset)s",
        {"user_id": g.user["user_id"], "limit": PAGE_SIZE + 1,
         "offset": offset},
    )
    has_next = len(rows) > PAGE_SIZE
    return render_template(
        "transactions/list.html", transactions=rows[:PAGE_SIZE],
        page=page, has_next=has_next,
        user_has_accounts=bool(user_accounts(g.user["user_id"])),
    )


@bp.route("/transactions/new", methods=["GET", "POST"])
def new_transaction():
    """Record income or an expense; the balance moves atomically (FR-03)."""
    user_id = g.user["user_id"]
    accounts = user_accounts(user_id)
    categories = usable_categories(user_id)
    values, errors = {}, []
    if request.method == "POST":
        values, errors = parse_tx_form(request.form, accounts, categories)
        if not errors:
            try:
                rows = execute(INSERT_TX_SQL, {
                    "user_id": user_id,
                    "account_id": int(values["account_id"]),
                    "category_id": int(values["category_id"]),
                    "amount": values["amount"], "date": values["date"],
                    "type": values["type"],
                    "description": values["description"] or None,
                })
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if rows:
                    flash("Transaction recorded. New balance: "
                          "%.2f." % rows[0]["balance"], "success")
                    return redirect(url_for("transactions."
                                            "list_transactions"))
                errors.append("That account or category is not available.")
    return render_template(
        "transactions/new.html", accounts=accounts, categories=categories,
        values=values, errors=errors, today=date.today().isoformat(),
    )


@bp.route("/transactions/<int:transaction_id>/delete", methods=["POST"])
def delete_transaction(transaction_id):
    """Delete a transaction and return its effect to the balance (FR-03)."""
    rows = execute(DELETE_TX_SQL, {"transaction_id": transaction_id,
                                   "user_id": g.user["user_id"]})
    if rows:
        flash("Transaction deleted. New balance: %.2f."
              % rows[0]["balance"], "success")
    else:
        flash("Transaction not found.", "error")
    return redirect(url_for("transactions.list_transactions"))


@bp.route("/reports")
def reports():
    """FR-11 spending history: Q-03 (monthly) and Q-04 (by category)."""
    date_from = request.args.get("date_from", "2026-01-01")
    date_to = request.args.get("date_to", "2026-12-31")
    valid = True
    try:
        if date.fromisoformat(date_to) < date.fromisoformat(date_from):
            valid = False
    except ValueError:
        valid = False
    monthly, by_category = [], []
    if valid:
        params = {"user_id": g.user["user_id"], "date_from": date_from,
                  "date_to": date_to}
        monthly = fetch_all(read_query("q03_monthly_income_expense"), params)
        by_category = fetch_all(read_query("q04_spending_by_category"),
                                params)
    return render_template(
        "transactions/reports.html", monthly=monthly, by_category=by_category,
        date_from=date_from, date_to=date_to, valid=valid,
    )


@bp.route("/categories", methods=["GET", "POST"])
def categories():
    """List usable categories and add a custom one (FR-05)."""
    user_id = g.user["user_id"]
    errors = []
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name or len(name) > 50:
            errors.append("Category name is required (max 50 characters).")
        else:
            try:
                execute(
                    "INSERT INTO Categories (name, is_default, user_id) "
                    "VALUES (%(name)s, FALSE, %(user_id)s)",
                    {"name": name, "user_id": user_id},
                )
            except psycopg2.errors.UniqueViolation:
                errors.append("You already have a category with that name.")
            else:
                flash("Category added.", "success")
                return redirect(url_for("transactions.categories"))
    return render_template("transactions/categories.html",
                           categories=usable_categories(user_id),
                           errors=errors)


@bp.route("/categories/<int:category_id>/delete", methods=["POST"])
def delete_category(category_id):
    """Delete one of the user's own categories (defaults are protected)."""
    try:
        rows = execute(
            "DELETE FROM Categories "
            "WHERE category_id = %(category_id)s AND user_id = %(user_id)s "
            "RETURNING category_id",
            {"category_id": category_id, "user_id": g.user["user_id"]},
        )
    except psycopg2.errors.ForeignKeyViolation:
        flash("This category is used by transactions and cannot be deleted.",
              "error")
    else:
        flash("Category deleted." if rows else "Category not found.",
              "success" if rows else "error")
    return redirect(url_for("transactions.categories"))
