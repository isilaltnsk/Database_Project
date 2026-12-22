"""Admin pages: user activity overview (Q-02) and user deactivation.

FR-01 / FR-10 (Milestone 2 CRUD plan): the Admin can deactivate a
rule-breaking user (soft delete, history kept) and reactivate an inactive
account. Admin accounts themselves can not be changed here.
"""
from flask import (Blueprint, abort, flash, redirect, render_template,
                   request, url_for)

from auth import admin_required
from db import fetch_all, get_connection, read_query

bp = Blueprint("admin_users", __name__, url_prefix="/admin")

PER_PAGE = 20
MAX_PAGE = 100000  # keeps OFFSET far below the BIGINT limit

# Lock the user row and the budgets where the user is an active member,
# so role changes and removals in those budgets wait for this transaction.
LOCK_USER = (
    "SELECT user_id FROM Users WHERE user_id = %(user_id)s "
    "AND role = 'User' AND is_active FOR UPDATE"
)
LOCK_BUDGETS = (
    "SELECT b.budget_id FROM SharedBudgets b "
    "JOIN BudgetMembers bm ON bm.budget_id = b.budget_id "
    "WHERE bm.user_id = %(user_id)s AND bm.is_active "
    "ORDER BY b.budget_id FOR UPDATE OF b"
)
# Milestone 2 rule: if the user is the last active Budget Manager of a
# budget that still has other active members, the member who joined first
# becomes Budget Manager, so no budget is left without a manager.
PROMOTE_SUCCESSOR = """
    UPDATE BudgetMembers bm SET role = 'Budget Manager'
    FROM (SELECT DISTINCT ON (o.budget_id) o.budget_id, o.user_id
          FROM BudgetMembers me
          JOIN BudgetMembers o ON o.budget_id = me.budget_id
                              AND o.user_id <> me.user_id AND o.is_active
          WHERE me.user_id = %(user_id)s AND me.is_active
            AND me.role = 'Budget Manager'
            AND NOT EXISTS (SELECT 1 FROM BudgetMembers x
                            WHERE x.budget_id = me.budget_id
                              AND x.user_id <> me.user_id
                              AND x.is_active
                              AND x.role = 'Budget Manager')
          ORDER BY o.budget_id, o.joined_at, o.user_id) pick
    WHERE bm.budget_id = pick.budget_id AND bm.user_id = pick.user_id
    RETURNING bm.budget_id
"""
DEACTIVATE_USER = (
    "WITH closed AS (UPDATE Users SET is_active = FALSE "
    "WHERE user_id = %(user_id)s RETURNING user_id) "
    "UPDATE BudgetMembers SET is_active = FALSE "
    "WHERE is_active AND user_id IN (SELECT user_id FROM closed)"
)
# Budget memberships stay inactive: a manager can invite the user again.
REACTIVATE_USER = (
    "UPDATE Users SET is_active = TRUE WHERE user_id = %(user_id)s "
    "AND role = 'User' AND NOT is_active RETURNING username"
)


def deactivate_user(user_id):
    """Deactivate the user and their memberships in ONE transaction.

    Returns the number of budgets that got a new Budget Manager, or None
    when the user does not exist, is an Admin or is already inactive.
    """
    params = {"user_id": user_id}
    conn = get_connection()
    try:
        with conn:  # commit on success, rollback on any error
            with conn.cursor() as cur:
                cur.execute(LOCK_USER, params)
                if cur.fetchone() is None:
                    return None
                cur.execute(LOCK_BUDGETS, params)
                cur.execute(PROMOTE_SUCCESSOR, params)
                promoted = len(cur.fetchall())
                cur.execute(DEACTIVATE_USER, params)
                return promoted
    finally:
        conn.close()


@bp.route("/users")
@admin_required
def users_page():
    """Q-02: every user with accounts, transactions and budgets."""
    min_tx = min(max(request.args.get("min_tx", 0, type=int), 0),
                 10_000_000)
    page = min(max(request.args.get("page", 1, type=int), 1), MAX_PAGE)
    rows = fetch_all(
        read_query("q02_admin_user_activity"),
        # one extra row tells us whether a next page exists
        {"min_tx": min_tx, "limit": PER_PAGE + 1,
         "offset": (page - 1) * PER_PAGE},
    )
    return render_template("admin/users.html", users=rows[:PER_PAGE],
                           has_next=len(rows) > PER_PAGE, page=page,
                           min_tx=min_tx)


def back_to_list():
    """Return to the page and filter the admin came from."""
    page = min(max(request.form.get("page", 1, type=int), 1), MAX_PAGE)
    min_tx = min(max(request.form.get("min_tx", 0, type=int), 0),
                 10_000_000)
    return redirect(url_for("admin_users.users_page", page=page,
                            min_tx=min_tx or None))


@bp.route("/users/<int:user_id>/deactivate", methods=["POST"])
@admin_required
def deactivate(user_id):
    """Soft-delete a rule-breaking user (FR-01, FR-10)."""
    if not 0 < user_id < 2 ** 31:
        abort(404)
    promoted = deactivate_user(user_id)
    if promoted is None:
        flash("Only an active user (not an Admin) can be deactivated.",
              "error")
    else:
        message = "User deactivated. Their data is kept."
        if promoted:
            message += (" %d shared budget(s) got a new Budget Manager."
                        % promoted)
        flash(message, "success")
    return back_to_list()


@bp.route("/users/<int:user_id>/reactivate", methods=["POST"])
@admin_required
def reactivate(user_id):
    """Reactivate an inactive user account (FR-01, FR-10)."""
    if not 0 < user_id < 2 ** 31:
        abort(404)
    conn = get_connection()
    try:
        with conn:
            with conn.cursor() as cur:
                cur.execute(REACTIVATE_USER, {"user_id": user_id})
                row = cur.fetchone()
    finally:
        conn.close()
    if row is None:
        flash("Only an inactive user (not an Admin) can be reactivated.",
              "error")
    else:
        flash("User %s reactivated. They can log in again; budget "
              "managers can invite them back." % row[0], "success")
    return back_to_list()
