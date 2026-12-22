"""Transaction and category pages (Mehmet Arda Oncel: FR-03, FR-05, FR-11).

Every write to Transactions moves the owning Accounts.balance in the SAME
database statement (a data-modifying CTE), so a stored balance can never
drift away from the transaction history -- this is the atomic money handling
of FR-03. An expense can also be booked on a shared budget the user belongs
to (it then counts in Q-01, Q-08 and Q-10). Transactions can be filtered and
edited; an edit moves the old and the new account balance in one database
transaction. Users manage (add, rename, delete) their own custom categories
(FR-05) and read their spending history through Q-03 and Q-04 (FR-11).
The members of a shared budget see its expenses by month and category
(FR-11, shared spending); a Budget Manager can edit or delete any expense
of the budget, and the member's account balance moves in the same database
transaction (Milestone 2 CRUD plan, FR-03 / FR-04).

Auth, sessions and CSRF are enforced for the whole app in ``auth.load_user``,
so these routes only read ``g.user`` and guard every query by user_id.
"""
from datetime import date
from decimal import Decimal, InvalidOperation

import psycopg2.errors
import psycopg2.extras
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, url_for)

from budgets import load_budget, load_managed_budget
from db import execute, fetch_all, fetch_one, get_connection, read_query

bp = Blueprint("transactions", __name__)

MAX_AMOUNT = Decimal("9999999999.99")  # NUMERIC(12,2) upper bound
PAGE_SIZE = 20
MAX_PAGE = 100000  # keeps OFFSET far below the BIGINT limit (no HTTP 500)
FILTER_FIELDS = ("account_id", "category_id", "type", "budget_id",
                 "date_from", "date_to")

# A shared-budget expense is only valid when the user is an active member,
# the date is inside the budget period, the type is expense and the
# category is a default one (shared categories). NULL budget = personal.
BUDGET_OK = (
    "(%(budget_id)s::INT IS NULL OR (%(type)s = 'expense' AND c.is_default"
    " AND EXISTS (SELECT 1 FROM BudgetMembers bm"
    " JOIN SharedBudgets b ON b.budget_id = bm.budget_id"
    " WHERE bm.budget_id = %(budget_id)s AND bm.user_id = %(user_id)s"
    " AND bm.is_active"
    " AND %(date)s::DATE BETWEEN b.start_date AND b.end_date)))"
)

# Record a transaction and move the account balance in one atomic statement.
# The INSERT ... SELECT only matches when the account belongs to the user and
# the category is usable by them (a shared default or their own), so a forged
# account_id/category_id simply inserts nothing and the balance is untouched.
INSERT_TX_SQL = (
    "WITH new_tx AS ("
    " INSERT INTO Transactions"
    " (account_id, category_id, budget_id, amount, date, type, description)"
    " SELECT a.account_id, c.category_id, %(budget_id)s, %(amount)s,"
    " %(date)s, %(type)s, %(description)s"
    " FROM Accounts a"
    " JOIN Categories c ON c.category_id = %(category_id)s"
    " AND (c.is_default OR c.user_id = %(user_id)s)"
    " WHERE a.account_id = %(account_id)s AND a.user_id = %(user_id)s"
    " AND " + BUDGET_OK +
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

# Edit: the old row is locked, the new values are written only when the new
# account/category/budget are allowed for the user, then the old effect is
# taken back and the new effect applied -- all in one DB transaction.
LOCK_OLD_TX = (
    "SELECT t.account_id, t.amount, t.type FROM Transactions t"
    " JOIN Accounts a ON a.account_id = t.account_id"
    " WHERE t.transaction_id = %(transaction_id)s"
    " AND a.user_id = %(user_id)s FOR UPDATE OF t"
)
UPDATE_TX_SQL = (
    "UPDATE Transactions t SET account_id = a.account_id,"
    " category_id = c.category_id, budget_id = %(budget_id)s,"
    " amount = %(amount)s, date = %(date)s, type = %(type)s,"
    " description = %(description)s"
    " FROM Accounts a"
    " JOIN Categories c ON c.category_id = %(category_id)s"
    " AND (c.is_default OR c.user_id = %(user_id)s)"
    " WHERE t.transaction_id = %(transaction_id)s"
    " AND a.account_id = %(account_id)s AND a.user_id = %(user_id)s"
    " AND " + BUDGET_OK +
    " RETURNING t.account_id, t.amount, t.type"
)
MOVE_BALANCE = (
    "UPDATE Accounts SET balance = balance + %(delta)s"
    " WHERE account_id = %(account_id)s RETURNING balance"
)

# --- Shared-budget expenses (FR-11 shared spending, FR-03 / FR-04) -------
# Every filter below is limited to the budget that load_budget() already
# checked: the current user is an active member of it.
BUDGET_FILTER = (
    " WHERE t.budget_id = %(budget_id)s"
    " AND (%(date_from)s::DATE IS NULL OR t.date >= %(date_from)s)"
    " AND (%(date_to)s::DATE IS NULL OR t.date <= %(date_to)s)"
)
BUDGET_EXPENSES_SQL = (
    "SELECT t.transaction_id, t.date, t.amount, t.description,"
    " c.name AS category, u.username AS member"
    " FROM Transactions t"
    " JOIN Accounts a ON a.account_id = t.account_id"
    " JOIN Users u ON u.user_id = a.user_id"
    " JOIN Categories c ON c.category_id = t.category_id"
    + BUDGET_FILTER +
    " ORDER BY t.date DESC, t.transaction_id DESC"
    " LIMIT %(limit)s OFFSET %(offset)s"
)
BUDGET_BY_MONTH_SQL = (
    "SELECT to_char(date_trunc('month', t.date), 'YYYY-MM') AS month,"
    " COUNT(*) AS expenses, SUM(t.amount) AS total"
    " FROM Transactions t" + BUDGET_FILTER +
    " GROUP BY date_trunc('month', t.date) ORDER BY month"
)
BUDGET_BY_CATEGORY_SQL = (
    "SELECT c.name AS category, COUNT(*) AS expenses,"
    " SUM(t.amount) AS total,"
    " ROUND(SUM(t.amount) * 100"
    " / NULLIF(SUM(SUM(t.amount)) OVER (), 0), 1) AS share_percent"
    " FROM Transactions t"
    " JOIN Categories c ON c.category_id = t.category_id" + BUDGET_FILTER +
    " GROUP BY c.category_id, c.name ORDER BY total DESC, c.name"
)
# A Budget Manager deletes any expense of the budget; the member's balance
# gets the amount back in the same statement.
MANAGER_OK = (
    "EXISTS (SELECT 1 FROM BudgetMembers bm"
    " WHERE bm.budget_id = t.budget_id AND bm.user_id = %(user_id)s"
    " AND bm.is_active AND bm.role = 'Budget Manager')"
)
MANAGER_DELETE_SQL = (
    "WITH gone AS ("
    " DELETE FROM Transactions t"
    " WHERE t.transaction_id = %(transaction_id)s"
    " AND t.budget_id = %(budget_id)s AND " + MANAGER_OK +
    " RETURNING t.account_id, t.amount, t.type)"
    "UPDATE Accounts a"
    " SET balance = a.balance"
    " - CASE WHEN gone.type = 'income' THEN gone.amount"
    " ELSE -gone.amount END"
    " FROM gone WHERE a.account_id = gone.account_id"
    " RETURNING a.account_id"
)
MANAGER_LOCK_SQL = (
    "SELECT t.account_id, t.amount, t.type FROM Transactions t"
    " WHERE t.transaction_id = %(transaction_id)s"
    " AND t.budget_id = %(budget_id)s AND " + MANAGER_OK +
    " FOR UPDATE OF t"
)
# The account and the type stay the same; the new date must be inside the
# budget period and the category a default one (same rules as BUDGET_OK).
MANAGER_UPDATE_SQL = (
    "UPDATE Transactions t SET category_id = c.category_id,"
    " amount = %(amount)s, date = %(date)s, description = %(description)s"
    " FROM Categories c, SharedBudgets b"
    " WHERE t.transaction_id = %(transaction_id)s"
    " AND t.budget_id = %(budget_id)s AND b.budget_id = t.budget_id"
    " AND c.category_id = %(category_id)s AND c.is_default"
    " AND %(date)s::DATE BETWEEN b.start_date AND b.end_date"
    " RETURNING t.account_id, t.amount, t.type"
)


def signed(row):
    """Effect of a transaction on its account balance."""
    return row["amount"] if row["type"] == "income" else -row["amount"]


def update_transaction(params):
    """Run the edit in one transaction; return the new balance or None."""
    conn = get_connection()
    try:
        with conn:  # commit on success, rollback on any error
            with conn.cursor(
                    cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(LOCK_OLD_TX, params)
                old = cur.fetchone()
                if old is None:
                    return None
                cur.execute(UPDATE_TX_SQL, params)
                new = cur.fetchone()
                if new is None:
                    conn.rollback()
                    return None
                cur.execute(MOVE_BALANCE, {"delta": -signed(old),
                                           "account_id": old["account_id"]})
                cur.execute(MOVE_BALANCE, {"delta": signed(new),
                                           "account_id": new["account_id"]})
                return cur.fetchone()["balance"]
    finally:
        conn.close()


def manager_update(params):
    """Budget Manager edit in one transaction; True when it was saved."""
    conn = get_connection()
    try:
        with conn:  # commit on success, rollback on any error
            with conn.cursor(
                    cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(MANAGER_LOCK_SQL, params)
                old = cur.fetchone()
                if old is None:
                    return False
                cur.execute(MANAGER_UPDATE_SQL, params)
                new = cur.fetchone()
                if new is None:
                    conn.rollback()
                    return False
                cur.execute(MOVE_BALANCE, {
                    "delta": signed(new) - signed(old),
                    "account_id": old["account_id"]})
                return True
    finally:
        conn.close()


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


def user_budgets(user_id):
    """Shared budgets the user actively belongs to (budget selector)."""
    return fetch_all(
        "SELECT b.budget_id, b.name, b.start_date, b.end_date "
        "FROM SharedBudgets b JOIN BudgetMembers bm "
        "ON bm.budget_id = b.budget_id "
        "WHERE bm.user_id = %(user_id)s AND bm.is_active ORDER BY b.name",
        {"user_id": user_id},
    )


def parse_tx_form(form, accounts, categories, budgets=()):
    """Validate the transaction form. Returns (values, errors)."""
    values = {
        "account_id": form.get("account_id", "").strip(),
        "category_id": form.get("category_id", "").strip(),
        "type": form.get("type", "").strip(),
        "amount": form.get("amount", "").strip(),
        "date": form.get("date", "").strip(),
        "description": form.get("description", "").strip(),
        "budget_id": form.get("budget_id", "").strip(),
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
    if values["budget_id"]:
        budget = next((b for b in budgets
                       if str(b["budget_id"]) == values["budget_id"]), None)
        category = next((c for c in categories
                         if str(c["category_id"]) == values["category_id"]),
                        None)
        if budget is None:
            errors.append("Choose one of your shared budgets.")
        else:
            if values["type"] != "expense":
                errors.append("Only expenses can be booked on a shared "
                              "budget.")
            if category is not None and not category["is_default"]:
                errors.append("Shared-budget expenses must use a default "
                              "category.")
            try:
                day = date.fromisoformat(values["date"])
                if not budget["start_date"] <= day <= budget["end_date"]:
                    errors.append("The date is outside the budget period "
                                  "(%s - %s)." % (budget["start_date"],
                                                  budget["end_date"]))
            except ValueError:
                pass
    return values, errors


def tx_params(values, user_id):
    """SQL parameters from validated form values."""
    return {
        "user_id": user_id,
        "account_id": int(values["account_id"]),
        "category_id": int(values["category_id"]),
        "budget_id": int(values["budget_id"]) if values["budget_id"]
        else None,
        "amount": values["amount"], "date": values["date"],
        "type": values["type"],
        "description": values["description"] or None,
    }


def int_arg(name):
    """An optional positive integer filter from the URL (None if absent)."""
    value = request.args.get(name, type=int)
    return value if value is not None and 0 < value < 2 ** 31 else None


def date_arg(name):
    """An optional YYYY-MM-DD filter from the URL (None if invalid)."""
    try:
        return date.fromisoformat(request.args.get(name, ""))
    except ValueError:
        return None


@bp.route("/transactions")
def list_transactions():
    """Filtered, paginated list of the user's transactions (FR-03)."""
    user_id = g.user["user_id"]
    page = min(max(request.args.get("page", 1, type=int), 1), MAX_PAGE)
    tx_type = request.args.get("type", "")
    budget_arg = request.args.get("budget_id", "")
    filters = {
        "account_id": int_arg("account_id"),
        "category_id": int_arg("category_id"),
        "type": tx_type if tx_type in ("income", "expense") else None,
        "budget_id": int_arg("budget_id"),
        "personal": budget_arg == "none",
        "date_from": date_arg("date_from"),
        "date_to": date_arg("date_to"),
    }
    rows = fetch_all(
        "SELECT t.transaction_id, t.date, t.type, t.amount, t.description, "
        "c.name AS category, a.name AS account, b.name AS budget "
        "FROM Transactions t "
        "JOIN Accounts a ON a.account_id = t.account_id "
        "JOIN Categories c ON c.category_id = t.category_id "
        "LEFT JOIN SharedBudgets b ON b.budget_id = t.budget_id "
        "WHERE a.user_id = %(user_id)s "
        "AND (%(account_id)s::INT IS NULL OR t.account_id = %(account_id)s) "
        "AND (%(category_id)s::INT IS NULL "
        "OR t.category_id = %(category_id)s) "
        "AND (%(type)s::TEXT IS NULL OR t.type = %(type)s) "
        "AND (%(budget_id)s::INT IS NULL OR t.budget_id = %(budget_id)s) "
        "AND (NOT %(personal)s OR t.budget_id IS NULL) "
        "AND (%(date_from)s::DATE IS NULL OR t.date >= %(date_from)s) "
        "AND (%(date_to)s::DATE IS NULL OR t.date <= %(date_to)s) "
        "ORDER BY t.date DESC, t.transaction_id DESC "
        "LIMIT %(limit)s OFFSET %(offset)s",
        dict(filters, user_id=user_id, limit=PAGE_SIZE + 1,
             offset=(page - 1) * PAGE_SIZE),
    )
    has_next = len(rows) > PAGE_SIZE
    accounts = user_accounts(user_id)
    args = {k: request.args.get(k, "") for k in FILTER_FIELDS
            if request.args.get(k)}
    return render_template(
        "transactions/list.html", transactions=rows[:PAGE_SIZE],
        page=page, has_next=has_next, user_has_accounts=bool(accounts),
        accounts=accounts, categories=usable_categories(user_id),
        budgets=user_budgets(user_id), args=args,
    )


@bp.route("/transactions/new", methods=["GET", "POST"])
def new_transaction():
    """Record income or an expense; the balance moves atomically (FR-03)."""
    user_id = g.user["user_id"]
    accounts = user_accounts(user_id)
    categories = usable_categories(user_id)
    budgets = user_budgets(user_id)
    values, errors = {}, []
    if request.method == "POST":
        values, errors = parse_tx_form(request.form, accounts, categories,
                                       budgets)
        if not errors:
            try:
                rows = execute(INSERT_TX_SQL, tx_params(values, user_id))
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if rows:
                    flash("Transaction recorded. New balance: "
                          "%.2f." % rows[0]["balance"], "success")
                    return redirect(url_for("transactions."
                                            "list_transactions"))
                errors.append("That account, category or budget is not "
                              "available.")
    return render_template(
        "transactions/new.html", accounts=accounts, categories=categories,
        budgets=budgets, values=values, errors=errors, tx=None,
        today=date.today().isoformat(),
    ), 400 if errors else 200


@bp.route("/transactions/<int:transaction_id>/edit",
          methods=["GET", "POST"])
def edit_transaction(transaction_id):
    """Change a transaction; both balances move in one transaction."""
    user_id = g.user["user_id"]
    tx = fetch_one(
        "SELECT t.* FROM Transactions t "
        "JOIN Accounts a ON a.account_id = t.account_id "
        "WHERE t.transaction_id = %(transaction_id)s "
        "AND a.user_id = %(user_id)s",
        {"transaction_id": transaction_id, "user_id": user_id},
    )
    if tx is None:
        abort(404)
    accounts = user_accounts(user_id)
    categories = usable_categories(user_id)
    budgets = user_budgets(user_id)
    values = {k: "" if tx[k] is None else str(tx[k])
              for k in ("account_id", "category_id", "type", "amount",
                        "date", "description", "budget_id")}
    errors = []
    if request.method == "POST":
        values, errors = parse_tx_form(request.form, accounts, categories,
                                       budgets)
        if not errors:
            try:
                balance = update_transaction(dict(
                    tx_params(values, user_id),
                    transaction_id=transaction_id))
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if balance is not None:
                    flash("Transaction updated. Balance of the account: "
                          "%.2f." % balance, "success")
                    return redirect(url_for("transactions."
                                            "list_transactions"))
                errors.append("That account, category or budget is not "
                              "available.")
    return render_template(
        "transactions/new.html", accounts=accounts, categories=categories,
        budgets=budgets, values=values, errors=errors, tx=tx,
        today=date.today().isoformat(),
    ), 400 if errors else 200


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


def default_categories():
    """Shared-budget expenses use the default categories."""
    return fetch_all(
        "SELECT category_id, name, TRUE AS is_default FROM Categories "
        "WHERE is_default ORDER BY name")


@bp.route("/budgets/<int:budget_id>/expenses")
def budget_expenses(budget_id):
    """All members' expenses of a shared budget, by month and category."""
    budget = load_budget(budget_id)  # 404 unless an active member
    page = min(max(request.args.get("page", 1, type=int), 1), MAX_PAGE)
    params = {"budget_id": budget_id, "date_from": date_arg("date_from"),
              "date_to": date_arg("date_to")}
    rows = fetch_all(BUDGET_EXPENSES_SQL, dict(
        params, limit=PAGE_SIZE + 1, offset=(page - 1) * PAGE_SIZE))
    by_month = fetch_all(BUDGET_BY_MONTH_SQL, params)
    args = {k: str(v) for k, v in params.items()
            if k != "budget_id" and v is not None}
    return render_template(
        "transactions/budget_expenses.html", budget=budget,
        expenses=rows[:PAGE_SIZE], has_next=len(rows) > PAGE_SIZE,
        page=page, by_month=by_month,
        by_category=fetch_all(BUDGET_BY_CATEGORY_SQL, params),
        total=sum(m["total"] for m in by_month), args=args,
    )


@bp.route("/budgets/<int:budget_id>/expenses/<int:transaction_id>/edit",
          methods=["GET", "POST"])
def manager_edit_expense(budget_id, transaction_id):
    """A Budget Manager corrects a member's shared-budget expense."""
    budget = load_managed_budget(budget_id)  # 403 unless a manager
    tx = fetch_one(
        "SELECT t.transaction_id, t.amount, t.date, t.description,"
        " t.category_id, u.username AS member FROM Transactions t"
        " JOIN Accounts a ON a.account_id = t.account_id"
        " JOIN Users u ON u.user_id = a.user_id"
        " WHERE t.transaction_id = %(transaction_id)s"
        " AND t.budget_id = %(budget_id)s",
        {"transaction_id": transaction_id, "budget_id": budget_id},
    )
    if tx is None:
        abort(404)
    categories = default_categories()
    values = {k: "" if tx[k] is None else str(tx[k])
              for k in ("category_id", "amount", "date", "description")}
    errors = []
    if request.method == "POST":
        form = dict(request.form.items(), type="expense",
                    account_id="0", budget_id=str(budget_id))
        values, errors = parse_tx_form(
            form, [{"account_id": 0}], categories, [budget])
        if not errors:
            try:
                saved = manager_update({
                    "user_id": g.user["user_id"], "budget_id": budget_id,
                    "transaction_id": transaction_id,
                    "category_id": int(values["category_id"]),
                    "amount": values["amount"], "date": values["date"],
                    "description": values["description"] or None})
            except psycopg2.errors.CheckViolation:
                errors.append("The database rejected these values.")
            else:
                if saved:
                    flash("Expense updated; the member's account balance "
                          "was adjusted.", "success")
                    return redirect(url_for("transactions.budget_expenses",
                                            budget_id=budget_id))
                errors.append("This expense can no longer be changed.")
    return render_template(
        "transactions/budget_expense_form.html", budget=budget, tx=tx,
        categories=categories, values=values, errors=errors,
    ), 400 if errors else 200


@bp.route("/budgets/<int:budget_id>/expenses/<int:transaction_id>/delete",
          methods=["POST"])
def manager_delete_expense(budget_id, transaction_id):
    """A Budget Manager deletes an expense; the balance is given back."""
    load_managed_budget(budget_id)  # 403 unless a manager
    rows = execute(MANAGER_DELETE_SQL, {
        "transaction_id": transaction_id, "budget_id": budget_id,
        "user_id": g.user["user_id"]})
    if rows:
        flash("Expense deleted; the member's account balance was "
              "restored.", "success")
    else:
        flash("Expense not found.", "error")
    return redirect(url_for("transactions.budget_expenses",
                            budget_id=budget_id))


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
        budgets=user_budgets(g.user["user_id"]),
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
                           errors=errors,
                           name=request.form.get("name", "")
                           ), 400 if errors else 200


@bp.route("/categories/<int:category_id>/rename", methods=["POST"])
def rename_category(category_id):
    """Rename one of the user's own categories (defaults are protected)."""
    name = request.form.get("name", "").strip()
    if not name or len(name) > 50:
        flash("Category name is required (max 50 characters).", "error")
        return redirect(url_for("transactions.categories"))
    try:
        rows = execute(
            "UPDATE Categories SET name = %(name)s "
            "WHERE category_id = %(category_id)s AND user_id = %(user_id)s "
            "AND NOT is_default RETURNING category_id",
            {"name": name, "category_id": category_id,
             "user_id": g.user["user_id"]},
        )
    except psycopg2.errors.UniqueViolation:
        flash("You already have a category with that name.", "error")
    else:
        flash("Category renamed." if rows else "Category not found.",
              "success" if rows else "error")
    return redirect(url_for("transactions.categories"))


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
