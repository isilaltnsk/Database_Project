"""Admin page: user activity overview (Q-02)."""
from flask import Blueprint, render_template, request

from auth import admin_required
from db import fetch_all, read_query

bp = Blueprint("admin_users", __name__, url_prefix="/admin")

PER_PAGE = 20


@bp.route("/users")
@admin_required
def users_page():
    """Q-02: every user with accounts, transactions and budgets."""
    min_tx = max(request.args.get("min_tx", 0, type=int), 0)
    page = max(request.args.get("page", 1, type=int), 1)
    rows = fetch_all(
        read_query("q02_admin_user_activity"),
        # one extra row tells us whether a next page exists
        {"min_tx": min_tx, "limit": PER_PAGE + 1,
         "offset": (page - 1) * PER_PAGE},
    )
    return render_template("admin/users.html", users=rows[:PER_PAGE],
                           has_next=len(rows) > PER_PAGE, page=page,
                           min_tx=min_tx)
