"""Savings goal pages (Ahmet Selim Sahinturk: FR-06, Q-05).

A goal tracks exactly one savings account of the same user (1:1). The saved
amount is not stored: Q-05 derives it from the balance of that account, so
progress changes only through transactions.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

from db import execute, fetch_all, fetch_one, read_query

bp = Blueprint("goals", __name__, url_prefix="/goals")

MAX_TARGET = Decimal("9999999999.99")  # NUMERIC(12,2) upper bound

# INSERT ... SELECT: a goal is only created when the account belongs to the
# user and is a savings account, so a forged account_id inserts nothing.
CREATE_GOAL_SQL = """
    INSERT INTO FinancialGoals
        (user_id, account_id, name, target_amount, deadline)
    SELECT a.user_id, a.account_id, %(name)s, %(target_amount)s,
           %(deadline)s
    FROM Accounts AS a
    WHERE a.account_id = %(account_id)s
      AND a.user_id = %(user_id)s
      AND a.type = 'savings'
    RETURNING goal_id
"""


@bp.before_request
def users_only():
    """Goals are personal; admins do not have any."""
    if g.user["role"] == "Admin":
        abort(403)


def load_goal(goal_id):
    """Return a goal of the logged-in user with its account, or 404."""
    goal = fetch_one(
        """
        SELECT fg.goal_id, fg.account_id, fg.name, fg.target_amount,
               fg.deadline, a.name AS account_name, a.balance
        FROM FinancialGoals AS fg
        JOIN Accounts AS a ON a.account_id = fg.account_id
        WHERE fg.goal_id = %(goal_id)s
          AND fg.user_id = %(user_id)s
        """,
        {"goal_id": goal_id, "user_id": g.user["user_id"]},
    )
    if goal is None:
        abort(404)
    return goal


def free_savings_accounts():
    """Savings accounts of the user that do not track a goal yet."""
    return fetch_all(
        """
        SELECT a.account_id, a.name, a.balance
        FROM Accounts AS a
        WHERE a.user_id = %(user_id)s
          AND a.type = 'savings'
          AND NOT EXISTS (
              SELECT 1 FROM FinancialGoals AS fg
              WHERE fg.account_id = a.account_id
          )
        ORDER BY a.name
        """,
        {"user_id": g.user["user_id"]},
    )


def parse_goal_form(form, old_deadline=None):
    """Validate name, target and deadline. Returns (values, errors).

    An expired goal may keep its old deadline while other fields change.
    """
    values = {
        "name": form.get("name", "").strip(),
        "target_amount": form.get("target_amount", "").strip(),
        "deadline": form.get("deadline", "").strip(),
    }
    errors = []

    if not values["name"] or len(values["name"]) > 100:
        errors.append("Enter a goal name (max 100 characters).")

    try:
        target = Decimal(values["target_amount"])
        if (not target.is_finite() or target <= 0 or target > MAX_TARGET
                or target.as_tuple().exponent < -2):
            raise InvalidOperation
    except InvalidOperation:
        errors.append("Target must be a positive amount with at most "
                      "2 decimals.")

    try:
        deadline = date.fromisoformat(values["deadline"])
    except ValueError:
        errors.append("Enter a valid deadline.")
    else:
        if deadline <= date.today() and deadline != old_deadline:
            errors.append("The deadline must be in the future.")

    return values, errors


@bp.route("/")
def list_goals():
    """G02 / Q-05 - Goals of the user with their progress."""
    rows = fetch_all(read_query("q05_goal_progress"),
                     {"filter_user_id": g.user["user_id"]})
    return render_template("goals/list.html", goals=rows)


@bp.route("/new", methods=["GET", "POST"])
def create_goal():
    """G01 - Create a goal for one of the user's savings accounts."""
    accounts = free_savings_accounts()
    values, errors = {}, []

    if request.method == "POST":
        values, errors = parse_goal_form(request.form)
        values["account_id"] = request.form.get("account_id", "")
        if values["account_id"] not in {str(a["account_id"])
                                        for a in accounts}:
            errors.append("Choose one of your savings accounts that does "
                          "not have a goal yet.")
        if not errors:
            try:
                rows = execute(CREATE_GOAL_SQL,
                               dict(values, user_id=g.user["user_id"]))
            except psycopg2.errors.UniqueViolation:
                errors.append("This account already tracks a goal.")
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if rows:
                    flash("Savings goal created.", "success")
                    return redirect(url_for("goals.list_goals"))
                errors.append("That savings account is not available.")

    return render_template("goals/form.html", goal=None, accounts=accounts,
                           values=values, errors=errors)


@bp.route("/<int:goal_id>/edit", methods=["GET", "POST"])
def edit_goal(goal_id):
    """G03 - Change the name, target or deadline of a goal."""
    goal = load_goal(goal_id)
    values, errors = dict(goal), []

    if request.method == "POST":
        values, errors = parse_goal_form(request.form, goal["deadline"])
        if not errors:
            try:
                rows = execute(
                    """
                    UPDATE FinancialGoals
                    SET name = %(name)s,
                        target_amount = %(target_amount)s,
                        deadline = %(deadline)s
                    WHERE goal_id = %(goal_id)s
                      AND user_id = %(user_id)s
                    RETURNING goal_id
                    """,
                    dict(values, goal_id=goal_id,
                         user_id=g.user["user_id"]),
                )
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if not rows:
                    abort(404)
                flash("Savings goal updated.", "success")
                return redirect(url_for("goals.list_goals"))

    return render_template("goals/form.html", goal=goal, accounts=[],
                           values=values, errors=errors)


@bp.route("/<int:goal_id>/delete", methods=["POST"])
def delete_goal(goal_id):
    """G04 - Cancel a goal; the savings account and its money stay."""
    rows = execute(
        """
        DELETE FROM FinancialGoals
        WHERE goal_id = %(goal_id)s
          AND user_id = %(user_id)s
        RETURNING goal_id
        """,
        {"goal_id": goal_id, "user_id": g.user["user_id"]},
    )
    if not rows:
        abort(404)
    flash("Savings goal cancelled. The account was not changed.", "success")
    return redirect(url_for("goals.list_goals"))
