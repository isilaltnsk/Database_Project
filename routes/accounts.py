
"""Personal account management (FR-02)."""

from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (
    Blueprint, abort, flash, g, redirect,
    render_template, request, url_for,
)

from db import execute, fetch_all, fetch_one
from routes import admin_monitor, goals


bp = Blueprint("accounts", __name__, url_prefix="/accounts")

ACCOUNT_TYPES = ("cash", "bank", "credit_card", "savings")
MAX_BALANCE = Decimal("999999999999.99")


@bp.record_once
def register_related_pages(state):
    """Register the goal (FR-06) and admin (FR-10) pages with this module.

    app.py only imports routes.accounts, so the other pages of the same
    owner are added to the application here.
    """
    state.app.register_blueprint(goals.bp)
    state.app.register_blueprint(admin_monitor.bp)


@bp.before_request
def users_only():
    """Accounts are personal; admins only monitor (FR-10)."""
    if g.user["role"] == "Admin":
        abort(403)


def load_account(account_id):
    """Return an account owned by the logged-in user."""
    account = fetch_one(
        """
        SELECT account_id, name, type, balance, created_at
        FROM Accounts
        WHERE account_id = %(account_id)s
          AND user_id = %(user_id)s
        """,
        {
            "account_id": account_id,
            "user_id": g.user["user_id"],
        },
    )

    if account is None:
        abort(404)

    return account


@bp.route("/")
def list_accounts():
    """A02 - List the current user's accounts."""
    accounts = fetch_all(
        """
        SELECT account_id, name, type, balance, created_at
        FROM Accounts
        WHERE user_id = %(user_id)s
        ORDER BY created_at DESC, account_id DESC
        """,
        {"user_id": g.user["user_id"]},
    )

    return render_template(
        "accounts/list.html",
        accounts=accounts,
    )


@bp.route("/new", methods=["GET", "POST"])
def create_account():
    """A01 - Create a new personal account."""
    values = {}
    errors = []

    if request.method == "POST":
        values = {
            "name": request.form.get("name", "").strip(),
            "type": request.form.get("type", ""),
            "balance": request.form.get("balance", "0").strip(),
        }

        if not values["name"] or len(values["name"]) > 100:
            errors.append("Enter an account name (max 100 characters).")

        if values["type"] not in ACCOUNT_TYPES:
            errors.append("Select a valid account type.")

        try:
            balance = Decimal(values["balance"])

            if (
                not balance.is_finite()
                or abs(balance) > MAX_BALANCE
                or balance.as_tuple().exponent < -2
            ):
                raise InvalidOperation

        except InvalidOperation:
            errors.append("Enter a valid balance with up to 2 decimals.")

        if not errors:
            try:
                execute(
                    """
                    INSERT INTO Accounts
                        (user_id, name, type, balance)
                    VALUES
                        (%(user_id)s, %(name)s, %(type)s, %(balance)s)
                    RETURNING account_id
                    """,
                    {
                        "user_id": g.user["user_id"],
                        "name": values["name"],
                        "type": values["type"],
                        "balance": balance,
                    },
                )

            except psycopg2.errors.UniqueViolation:
                errors.append("An account with this name already exists.")

            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")

            else:
                flash("Account created successfully.", "success")
                return redirect(url_for("accounts.list_accounts"))

    return render_template(
        "accounts/form.html",
        account=None,
        values=values,
        errors=errors,
        account_types=ACCOUNT_TYPES,
    )


@bp.route("/<int:account_id>/edit", methods=["GET", "POST"])
def edit_account(account_id):
    """A03 - Rename an existing account."""
    account = load_account(account_id)
    values = dict(account)
    errors = []

    if request.method == "POST":
        values["name"] = request.form.get("name", "").strip()

        if not values["name"] or len(values["name"]) > 100:
            errors.append("Enter an account name (max 100 characters).")

        if not errors:
            try:
                rows = execute(
                    """
                    UPDATE Accounts
                    SET name = %(name)s
                    WHERE account_id = %(account_id)s
                      AND user_id = %(user_id)s
                    RETURNING account_id
                    """,
                    {
                        "name": values["name"],
                        "account_id": account_id,
                        "user_id": g.user["user_id"],
                    },
                )

            except psycopg2.errors.UniqueViolation:
                errors.append("An account with this name already exists.")

            else:
                if not rows:
                    abort(404)

                flash("Account updated successfully.", "success")
                return redirect(url_for("accounts.list_accounts"))

    return render_template(
        "accounts/form.html",
        account=account,
        values=values,
        errors=errors,
        account_types=ACCOUNT_TYPES,
    )


@bp.route("/<int:account_id>/delete", methods=["POST"])
def delete_account(account_id):
    """A04 - Delete an account only if it has no dependent records."""
    load_account(account_id)

    try:
        rows = execute(
            """
            DELETE FROM Accounts AS a
            WHERE a.account_id = %(account_id)s
              AND a.user_id = %(user_id)s
              AND NOT EXISTS (
                  SELECT 1 FROM Transactions AS t
                  WHERE t.account_id = a.account_id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM FinancialGoals AS fg
                  WHERE fg.account_id = a.account_id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM RecurringPayments AS rp
                  WHERE rp.account_id = a.account_id
              )
            RETURNING a.account_id
            """,
            {
                "account_id": account_id,
                "user_id": g.user["user_id"],
            },
        )

    except psycopg2.errors.ForeignKeyViolation:
        rows = []

    if rows:
        flash("Account deleted successfully.", "success")
    else:
        flash(
            "This account cannot be deleted because it has "
            "related financial records or no longer exists.",
            "error",
        )

    return redirect(url_for("accounts.list_accounts"))
