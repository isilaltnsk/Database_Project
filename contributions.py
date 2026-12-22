"""Contribution pages (FR-09, Q-09) and budget-vs-limit page (FR-12, Q-10).

Owner: Safa Oguzhan Disbudak (BudgetMembers, Contributions).

Rules (Milestone 2, CRUD plan):
- Only active members of a budget see its contributions.
- Only an active member can add a contribution; the SQL itself checks the
  membership (INSERT ... SELECT), so a removed member cannot add one.
- The date of a contribution must be inside the budget period.
- Members edit and delete only their own contributions, and only while
  they are still active members (EXISTS check in the SQL).
- Member totals come from Q-09, so former members keep their history.
- Budget Managers change members' roles (BudgetMembers). The owner always
  stays a Budget Manager, and nobody is demoted unless another active
  Budget Manager remains; the budget row is locked first (FOR UPDATE).
"""
from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg2.errors
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

from budgets import load_budget, load_managed_budget
from db import execute, fetch_all, fetch_one, get_connection, read_query

bp = Blueprint("contributions", __name__, url_prefix="/budgets")

MAX_AMOUNT = Decimal("9999999999.99")  # NUMERIC(12,2)
PER_PAGE = 20
MAX_PAGE = 100000  # keeps OFFSET far below the BIGINT limit

# The session user must still be an active member of the budget.
ACTIVE_MEMBER = (
    "EXISTS (SELECT 1 FROM BudgetMembers bm "
    "WHERE bm.budget_id = c.budget_id AND bm.user_id = c.user_id "
    "AND bm.is_active)"
)


@bp.before_request
def users_only():
    """Admins are never budget members, so these pages are not theirs."""
    if g.user["role"] == "Admin":
        abort(403)


def parse_contribution_form(form, budget):
    """Validate amount and date.

    Returns (values, data, errors): values are the texts typed (shown again
    in the form), data are the parsed Decimal and date sent to the SQL.
    """
    values = {
        "amount": form.get("amount", "").strip(),
        "date": form.get("date", "").strip(),
    }
    data, errors = {}, []
    try:
        amount = Decimal(values["amount"])
        if (not amount.is_finite() or amount <= 0 or amount > MAX_AMOUNT
                or amount.as_tuple().exponent < -2):
            raise InvalidOperation
        data["amount"] = amount
    except InvalidOperation:
        errors.append("Amount must be a positive number with at most "
                      "2 decimals (for example 150 or 99.90).")
    try:
        data["date"] = date.fromisoformat(values["date"])
        if data["date"] > date.today():
            errors.append("The date cannot be in the future.")
        elif not budget["start_date"] <= data["date"] <= budget["end_date"]:
            errors.append("The date is outside the budget period "
                          f"({budget['start_date']} - {budget['end_date']}).")
    except ValueError:
        errors.append("Enter a valid date.")
    return values, data, errors


def page_number():
    """?page= of the list, kept in 1..MAX_PAGE (bad values give 1)."""
    return min(max(request.args.get("page", 1, type=int), 1), MAX_PAGE)


def render_contributions(budget, values=None, errors=None, status=200):
    """The contributions page: Q-09 totals, the list and the add form."""
    budget_id = budget["budget_id"]
    totals = fetch_all(read_query("q09_contribution_totals"),
                       {"budget_id": budget_id})
    page = page_number()
    rows = fetch_all(
        "SELECT c.contribution_id, c.user_id, u.username, c.amount, c.date "
        "FROM Contributions c JOIN Users u ON u.user_id = c.user_id "
        "WHERE c.budget_id = %(budget_id)s "
        "ORDER BY c.date DESC, c.contribution_id DESC "
        "LIMIT %(limit)s OFFSET %(offset)s",
        # one extra row tells us whether a next page exists
        {"budget_id": budget_id, "limit": PER_PAGE + 1,
         "offset": (page - 1) * PER_PAGE},
    )
    grand_total = sum((t["total_contributed"] for t in totals), Decimal(0))
    count = sum(t["contributions"] for t in totals)
    mine = next((t for t in totals if t["user_id"] == g.user["user_id"]),
                None)
    if values is None:
        values = {"amount": "", "date": date.today().isoformat()}
    return render_template(
        "contributions/list.html", budget=budget, totals=totals,
        contributions=rows[:PER_PAGE], has_next=len(rows) > PER_PAGE,
        page=page, grand_total=grand_total, count=count, mine=mine,
        values=values, errors=errors or [], today=date.today().isoformat(),
    ), status


@bp.route("/<int:budget_id>/contributions")
def list_contributions(budget_id):
    """Q-09 member totals and every contribution of the budget."""
    return render_contributions(load_budget(budget_id))


@bp.route("/<int:budget_id>/contributions", methods=["POST"])
def add_contribution(budget_id):
    budget = load_budget(budget_id)
    values, data, errors = parse_contribution_form(request.form, budget)
    if not errors:
        try:
            # INSERT ... SELECT: 0 rows unless the user is an active member
            # and the date is inside the budget period.
            added = execute(
                "INSERT INTO Contributions (budget_id, user_id, amount, date) "
                "SELECT bm.budget_id, bm.user_id, %(amount)s, %(date)s "
                "FROM BudgetMembers bm "
                "JOIN SharedBudgets b ON b.budget_id = bm.budget_id "
                "WHERE bm.budget_id = %(budget_id)s "
                "AND bm.user_id = %(user_id)s AND bm.is_active "
                "AND %(date)s BETWEEN b.start_date AND b.end_date "
                "RETURNING contribution_id",
                dict(data, budget_id=budget_id,
                     user_id=g.user["user_id"]),
            )
        except psycopg2.errors.CheckViolation:
            errors.append("The database rejected this amount.")
        else:
            if added:
                flash("Contribution added.", "success")
                return redirect(url_for("contributions.list_contributions",
                                        budget_id=budget_id))
            errors.append("Only active members can add contributions.")
    return render_contributions(budget, values, errors, status=400)


def load_own_contribution(budget_id, contribution_id):
    """The user's own contribution in this budget; 404 otherwise."""
    row = fetch_one(
        "SELECT contribution_id, amount, date FROM Contributions "
        "WHERE contribution_id = %(cid)s AND budget_id = %(budget_id)s "
        "AND user_id = %(user_id)s",
        {"cid": contribution_id, "budget_id": budget_id,
         "user_id": g.user["user_id"]},
    )
    if row is None:
        abort(404)
    return row


@bp.route("/<int:budget_id>/contributions/<int:contribution_id>/edit",
          methods=["GET", "POST"])
def edit_contribution(budget_id, contribution_id):
    budget = load_budget(budget_id)
    row = load_own_contribution(budget_id, contribution_id)
    values = {"amount": row["amount"], "date": row["date"].isoformat()}
    errors = []
    if request.method == "POST":
        values, data, errors = parse_contribution_form(request.form, budget)
        if not errors:
            # The form check already keeps the new date in the budget period.
            try:
                changed = execute(
                    "UPDATE Contributions c "
                    "SET amount = %(amount)s, date = %(date)s "
                    "WHERE c.contribution_id = %(cid)s "
                    "AND c.budget_id = %(budget_id)s "
                    "AND c.user_id = %(user_id)s AND " + ACTIVE_MEMBER + " "
                    "RETURNING c.contribution_id",
                    dict(data, cid=contribution_id, budget_id=budget_id,
                         user_id=g.user["user_id"]),
                )
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected this amount.")
            else:
                if changed:
                    flash("Contribution updated.", "success")
                    return redirect(url_for(
                        "contributions.list_contributions",
                        budget_id=budget_id))
                errors.append("Only active members can change their "
                              "contributions.")
    return render_template("contributions/form.html", budget=budget,
                           contribution=row, values=values, errors=errors,
                           today=date.today().isoformat()
                           ), 400 if errors else 200


@bp.route("/<int:budget_id>/contributions/<int:contribution_id>/delete",
          methods=["POST"])
def delete_contribution(budget_id, contribution_id):
    load_budget(budget_id)
    load_own_contribution(budget_id, contribution_id)
    deleted = execute(
        "DELETE FROM Contributions c "
        "WHERE c.contribution_id = %(cid)s AND c.budget_id = %(budget_id)s "
        "AND c.user_id = %(user_id)s AND " + ACTIVE_MEMBER + " "
        "RETURNING c.contribution_id",
        {"cid": contribution_id, "budget_id": budget_id,
         "user_id": g.user["user_id"]},
    )
    if deleted:
        flash("Contribution deleted.", "success")
    else:
        flash("Only active members can delete their contributions.",
              "error")
    return redirect(url_for("contributions.list_contributions",
                            budget_id=budget_id))


ROLES = ("Budget Manager", "Regular")

LOCK_BUDGET = ("SELECT budget_id FROM SharedBudgets "
               "WHERE budget_id = %(budget_id)s FOR UPDATE")

# 0 rows unless: the actor is an active Budget Manager, the target is an
# active member with another role, and for a demotion the target is not
# the owner and another active Budget Manager remains.
CHANGE_ROLE = """
    UPDATE BudgetMembers bm
    SET role = %(role)s
    WHERE bm.budget_id = %(budget_id)s AND bm.user_id = %(user_id)s
      AND bm.is_active AND bm.role <> %(role)s
      AND EXISTS (SELECT 1 FROM BudgetMembers me
                  WHERE me.budget_id = bm.budget_id
                    AND me.user_id = %(actor_id)s
                    AND me.role = 'Budget Manager' AND me.is_active)
      AND (%(role)s = 'Budget Manager'
           OR (bm.user_id <> (SELECT owner_id FROM SharedBudgets
                              WHERE budget_id = bm.budget_id)
               AND EXISTS (SELECT 1 FROM BudgetMembers other
                           WHERE other.budget_id = bm.budget_id
                             AND other.user_id <> bm.user_id
                             AND other.role = 'Budget Manager'
                             AND other.is_active)))
    RETURNING bm.user_id, bm.role
"""


def change_role(budget_id, user_id, role):
    """Lock the budget row, then change the role: one DB transaction.

    The lock makes role changes of the same budget wait for each other, so
    two managers demoting each other at the same moment cannot leave the
    budget without a Budget Manager. Returns True if the role changed.
    """
    params = {"budget_id": budget_id, "user_id": user_id, "role": role,
              "actor_id": g.user["user_id"]}
    conn = get_connection()
    try:
        with conn:  # commit on success, rollback on any error
            with conn.cursor() as cur:
                cur.execute(LOCK_BUDGET, params)
                cur.execute(CHANGE_ROLE, params)
                return cur.rowcount == 1
    finally:
        conn.close()


@bp.route("/<int:budget_id>/members/<int:user_id>/role", methods=["POST"])
def set_role(budget_id, user_id):
    """A Budget Manager promotes a member or makes a manager Regular."""
    budget = load_managed_budget(budget_id)
    role = request.form.get("role", "")
    if role not in ROLES:
        abort(400)
    target = fetch_one(
        "SELECT u.username, bm.role, bm.is_active FROM BudgetMembers bm "
        "JOIN Users u ON u.user_id = bm.user_id "
        "WHERE bm.budget_id = %(budget_id)s AND bm.user_id = %(user_id)s",
        {"budget_id": budget_id, "user_id": user_id},
    )
    if target is None:
        abort(404)
    if change_role(budget_id, user_id, role):
        flash(f"{target['username']} is now {role}.", "success")
    elif not target["is_active"]:
        flash("Only active members can get a new role.", "error")
    elif target["role"] == role:
        flash(f"{target['username']} is already {role}.", "error")
    elif user_id == budget["owner_id"]:
        flash("The owner always stays a Budget Manager.", "error")
    else:
        flash("Not changed: the budget must keep at least one other "
              "active Budget Manager.", "error")
    return redirect(url_for("contributions.list_contributions",
                            budget_id=budget_id, _anchor="members"))


@bp.route("/<int:budget_id>/limits")
def budget_vs_limit(budget_id):
    """Q-10: each category limit against the budget's spending (FR-12)."""
    budget = load_budget(budget_id)
    rows = fetch_all(read_query("q10_budget_vs_limit"),
                     {"budget_id": budget_id})
    if rows:  # Q-10 repeats the whole budget's figures on every row
        overall = {key: rows[0][key] for key in
                   ("budget_limit", "budget_spent", "budget_used_percent")}
    else:  # no category limits yet: the budget's own figures only
        overall = fetch_one(
            "SELECT b.total_limit AS budget_limit, "
            "COALESCE(SUM(t.amount), 0) AS budget_spent, "
            "ROUND(COALESCE(SUM(t.amount), 0) * 100 / b.total_limit, 1) "
            "AS budget_used_percent "
            "FROM SharedBudgets b "
            "LEFT JOIN Transactions t ON t.budget_id = b.budget_id "
            "AND t.type = 'expense' "
            "WHERE b.budget_id = %(budget_id)s GROUP BY b.total_limit",
            {"budget_id": budget_id},
        )
    overall["remaining"] = overall["budget_limit"] - overall["budget_spent"]
    return render_template(
        "contributions/limits.html", budget=budget, limits=rows,
        overall=overall,
        exceeded=[r for r in rows if r["status"] == "exceeded"],
        near=[r for r in rows if r["status"] == "near limit"],
    )
