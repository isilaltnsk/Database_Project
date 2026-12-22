"""Shared budget pages: list (Q-01), create, edit, delete, members (FR-04).

Rules: whoever creates a budget becomes its Budget Manager and owner.
Budget Managers can edit the budget and invite/remove members; only the
owner can delete it. Members who are not managers can view it and leave.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

from db import execute, fetch_all, fetch_one, get_connection, read_query

bp = Blueprint("budgets", __name__, url_prefix="/budgets")

MAX_LIMIT = Decimal("9999999999.99")


@bp.before_request
def users_only():
    """Admins manage users, not budgets (admins are never members)."""
    if g.user["role"] == "Admin":
        abort(403)


def load_budget(budget_id):
    """Budget plus the current user's active role in it; 404 otherwise."""
    row = fetch_one(
        "SELECT b.budget_id, b.owner_id, b.name, b.total_limit, "
        "b.start_date, b.end_date, o.username AS owner_name, "
        "bm.role AS my_role "
        "FROM SharedBudgets b "
        "JOIN Users o ON o.user_id = b.owner_id "
        "JOIN BudgetMembers bm ON bm.budget_id = b.budget_id "
        "AND bm.user_id = %(user_id)s AND bm.is_active "
        "WHERE b.budget_id = %(budget_id)s",
        {"user_id": g.user["user_id"], "budget_id": budget_id},
    )
    if row is None:
        abort(404)
    return row


def load_managed_budget(budget_id):
    budget = load_budget(budget_id)
    if budget["my_role"] != "Budget Manager":
        abort(403)
    return budget


def parse_budget_form(form):
    """Validate the budget form. Returns (values, errors)."""
    values = {
        "name": form.get("name", "").strip(),
        "total_limit": form.get("total_limit", "").strip(),
        "start_date": form.get("start_date", "").strip(),
        "end_date": form.get("end_date", "").strip(),
    }
    errors = []
    if not values["name"] or len(values["name"]) > 100:
        errors.append("Name is required (max 100 characters).")
    try:
        limit = Decimal(values["total_limit"])
        if (not limit.is_finite() or limit <= 0 or limit > MAX_LIMIT
                or limit.as_tuple().exponent < -2):
            raise InvalidOperation
    except InvalidOperation:
        errors.append("Total limit must be a positive amount with at most "
                      "2 decimals.")
    try:
        start = date.fromisoformat(values["start_date"])
        end = date.fromisoformat(values["end_date"])
        if end <= start:
            errors.append("End date must be after the start date.")
    except ValueError:
        errors.append("Enter valid start and end dates.")
    return values, errors


@bp.route("/")
def list_budgets():
    """Q-01: every budget the user actively belongs to, with totals."""
    rows = fetch_all(read_query("q01_my_shared_budgets"),
                     {"user_id": g.user["user_id"]})
    return render_template("budgets/list.html", budgets=rows)


@bp.route("/new", methods=["GET", "POST"])
def create_budget():
    values, errors = {}, []
    if request.method == "POST":
        values, errors = parse_budget_form(request.form)
        if not errors:
            try:
                # One statement = atomic: budget and its manager row.
                row = execute(
                    "WITH b AS ("
                    " INSERT INTO SharedBudgets (owner_id, name, "
                    " total_limit, start_date, end_date) "
                    " VALUES (%(user_id)s, %(name)s, %(total_limit)s, "
                    " %(start_date)s, %(end_date)s) RETURNING budget_id) "
                    "INSERT INTO BudgetMembers (budget_id, user_id, role) "
                    "SELECT budget_id, %(user_id)s, 'Budget Manager' "
                    "FROM b RETURNING budget_id",
                    dict(values, user_id=g.user["user_id"]),
                )
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                flash("Shared budget created. You are its Budget Manager.",
                      "success")
                return redirect(url_for("budgets.show_budget",
                                        budget_id=row[0]["budget_id"]))
    return render_template("budgets/form.html", values=values, errors=errors,
                           budget=None)


@bp.route("/<int:budget_id>")
def show_budget(budget_id):
    budget = load_budget(budget_id)
    members = fetch_all(
        "SELECT u.user_id, u.username, bm.role, bm.joined_at "
        "FROM BudgetMembers bm JOIN Users u ON u.user_id = bm.user_id "
        "WHERE bm.budget_id = %(budget_id)s AND bm.is_active "
        "ORDER BY (bm.role = 'Budget Manager') DESC, u.username",
        {"budget_id": budget_id},
    )
    return render_template("budgets/detail.html", budget=budget,
                           members=members)


# First and last date of the budget's expenses and contributions; the
# edit form shows them when a new period would leave records outside it.
RECORD_SPAN = (
    "SELECT MIN(d) AS first_date, MAX(d) AS last_date FROM ("
    "SELECT date AS d FROM Transactions WHERE budget_id = %(budget_id)s "
    "UNION ALL "
    "SELECT date FROM Contributions WHERE budget_id = %(budget_id)s) x"
)


@bp.route("/<int:budget_id>/edit", methods=["GET", "POST"])
def edit_budget(budget_id):
    budget = load_managed_budget(budget_id)
    values = {
        "name": budget["name"], "total_limit": budget["total_limit"],
        "start_date": budget["start_date"], "end_date": budget["end_date"],
    }
    errors = []
    if request.method == "POST":
        values, errors = parse_budget_form(request.form)
        if not errors:
            try:
                # The new period must still contain every expense and
                # contribution of the budget; otherwise 0 rows change.
                saved = execute(
                    "UPDATE SharedBudgets b "
                    "SET name = %(name)s, total_limit = %(total_limit)s, "
                    "start_date = %(start_date)s, end_date = %(end_date)s "
                    "WHERE b.budget_id = %(budget_id)s "
                    "AND NOT EXISTS (SELECT 1 FROM Transactions t "
                    "WHERE t.budget_id = b.budget_id "
                    "AND t.date NOT BETWEEN %(start_date)s "
                    "AND %(end_date)s) "
                    "AND NOT EXISTS (SELECT 1 FROM Contributions c "
                    "WHERE c.budget_id = b.budget_id "
                    "AND c.date NOT BETWEEN %(start_date)s "
                    "AND %(end_date)s) "
                    "RETURNING b.budget_id",
                    dict(values, budget_id=budget_id),
                )
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if saved:
                    flash("Budget updated.", "success")
                    return redirect(url_for("budgets.show_budget",
                                            budget_id=budget_id))
                span = fetch_one(RECORD_SPAN, {"budget_id": budget_id})
                if span["first_date"] is None:  # budget deleted meanwhile
                    abort(404)
                errors.append(
                    "The new period must include all expenses and "
                    "contributions of this budget (from %s to %s)."
                    % (span["first_date"], span["last_date"]))
    return render_template("budgets/form.html", values=values, errors=errors,
                           budget=budget)


@bp.route("/<int:budget_id>/delete", methods=["POST"])
def delete_budget(budget_id):
    """Only the owner. Members, limits and contributions go with it."""
    budget = load_budget(budget_id)
    if budget["owner_id"] != g.user["user_id"]:
        abort(403)
    execute("DELETE FROM SharedBudgets WHERE budget_id = %(budget_id)s",
            {"budget_id": budget_id})
    flash("Shared budget deleted.", "success")
    return redirect(url_for("budgets.list_budgets"))


@bp.route("/<int:budget_id>/invite", methods=["POST"])
def invite_member(budget_id):
    load_managed_budget(budget_id)
    who = request.form.get("who", "").strip()
    target = fetch_one(
        "SELECT user_id FROM Users WHERE is_active AND role <> 'Admin' "
        "AND (username = %(who)s OR LOWER(email) = LOWER(%(who)s))",
        {"who": who},
    )
    if not who or target is None:
        flash("No active user with that username or e-mail.", "error")
    else:
        # A removed member can be invited again; an active one is untouched.
        added = execute(
            "INSERT INTO BudgetMembers (budget_id, user_id, role) "
            "VALUES (%(budget_id)s, %(user_id)s, 'Regular') "
            "ON CONFLICT (budget_id, user_id) DO UPDATE "
            "SET is_active = TRUE, role = 'Regular', "
            "joined_at = CURRENT_TIMESTAMP "
            "WHERE BudgetMembers.is_active = FALSE RETURNING user_id",
            {"budget_id": budget_id, "user_id": target["user_id"]},
        )
        if added:
            flash("Member added.", "success")
        else:
            flash("That user is already a member.", "error")
    return redirect(url_for("budgets.show_budget", budget_id=budget_id))


LOCK_BUDGET = ("SELECT budget_id FROM SharedBudgets "
               "WHERE budget_id = %(budget_id)s FOR UPDATE")

# 0 rows if the member is not active, or is the last active Budget Manager
# (Milestone 2 rule: a budget with members always keeps a manager).
DEACTIVATE_MEMBER = """
    UPDATE BudgetMembers bm SET is_active = FALSE
    WHERE bm.budget_id = %(budget_id)s AND bm.user_id = %(user_id)s
      AND bm.is_active
      AND (bm.role = 'Regular'
           OR EXISTS (SELECT 1 FROM BudgetMembers other
                      WHERE other.budget_id = bm.budget_id
                        AND other.user_id <> bm.user_id
                        AND other.role = 'Budget Manager'
                        AND other.is_active))
    RETURNING bm.user_id
"""


def deactivate_member(budget_id, user_id):
    """Lock the budget row, then deactivate the member: one transaction.

    The lock (same as in contributions.change_role) makes removals and role
    changes of one budget wait for each other, so two managers removing
    each other at the same time cannot leave the budget without a manager.
    """
    params = {"budget_id": budget_id, "user_id": user_id}
    conn = get_connection()
    try:
        with conn:  # commit on success, rollback on any error
            with conn.cursor() as cur:
                cur.execute(LOCK_BUDGET, params)
                cur.execute(DEACTIVATE_MEMBER, params)
                return cur.rowcount == 1
    finally:
        conn.close()


@bp.route("/<int:budget_id>/members/<int:user_id>/remove", methods=["POST"])
def remove_member(budget_id, user_id):
    """A manager removes a member, or a member leaves (history is kept)."""
    budget = load_budget(budget_id)
    is_manager = budget["my_role"] == "Budget Manager"
    if not (is_manager or user_id == g.user["user_id"]):
        abort(403)
    if user_id == budget["owner_id"]:
        flash("The owner cannot be removed. Delete the budget instead.",
              "error")
    elif deactivate_member(budget_id, user_id):
        flash("You left the budget." if user_id == g.user["user_id"]
              else "Member removed.", "success")
    else:
        flash("Not possible: the budget must keep at least one active "
              "Budget Manager. Make another member Budget Manager first.",
              "error")
        return redirect(url_for("budgets.show_budget", budget_id=budget_id))
    if user_id == g.user["user_id"]:
        return redirect(url_for("budgets.list_budgets"))
    return redirect(url_for("budgets.show_budget", budget_id=budget_id))
