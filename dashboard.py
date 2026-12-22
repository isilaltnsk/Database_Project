"""Dashboard: the home page of a user after login (NFR-03).

One page summarises the user's money: balances, the last 30 days, the
six-month trend (Q-03), top spending categories (Q-04), shared budgets
(Q-01), savings goals (Q-05), upcoming recurring payments and the latest
transactions. Every query is filtered by the session user's id and runs
as a parametrized SELECT, so the page only reads data (no writes).
"""
from datetime import date, timedelta

from flask import Blueprint, abort, g, render_template

from db import fetch_all, fetch_one, read_query

bp = Blueprint("dashboard", __name__)

MONTHS = 6          # length of the income / expense trend
LAST_DAYS = 30      # window of the summary tiles and top categories
UPCOMING_DAYS = 14  # recurring payments shown as "upcoming"


def month_start(day, months_back):
    """First day of the month that is months_back before day's month."""
    year, month = day.year, day.month - months_back
    while month < 1:
        month += 12
        year -= 1
    return date(year, month, 1)


@bp.route("/dashboard")
def home():
    if g.user["role"] == "Admin":
        abort(403)  # the Admin has no accounts or budgets
    user_id = g.user["user_id"]
    today = date.today()
    since = today - timedelta(days=LAST_DAYS)
    params = {"user_id": user_id}

    totals = fetch_one(
        "SELECT COUNT(*) AS accounts, COALESCE(SUM(balance), 0) AS balance "
        "FROM Accounts WHERE user_id = %(user_id)s",
        params,
    )
    recent = fetch_one(
        "SELECT "
        "COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'income'), 0) "
        "AS income, "
        "COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'expense'), 0) "
        "AS expense, COUNT(*) AS transactions "
        "FROM Transactions t "
        "JOIN Accounts a ON a.account_id = t.account_id "
        "WHERE a.user_id = %(user_id)s AND t.date > %(since)s "
        "AND t.date <= %(today)s",
        dict(params, since=since, today=today),
    )
    trend = fetch_all(read_query("q03_monthly_income_expense"), dict(
        params, date_from=month_start(today, MONTHS - 1), date_to=today))
    top = max([max(m["income"], m["expense"]) for m in trend] or [0]) or 1
    categories = fetch_all(read_query("q04_spending_by_category"), dict(
        params, date_from=since, date_to=today))[:5]
    budgets = fetch_all(read_query("q01_my_shared_budgets"), params)[:4]
    goals = fetch_all(read_query("q05_goal_progress"),
                      {"filter_user_id": user_id})[:4]
    upcoming = fetch_all(
        "SELECT rp.name, rp.amount, rp.next_date, a.name AS account "
        "FROM RecurringPayments rp "
        "JOIN Accounts a ON a.account_id = rp.account_id "
        "WHERE a.user_id = %(user_id)s "
        "AND rp.next_date <= %(until)s "
        "ORDER BY rp.next_date, rp.name LIMIT 5",
        dict(params, until=today + timedelta(days=UPCOMING_DAYS)),
    )
    latest = fetch_all(
        "SELECT t.date, t.type, t.amount, t.description, "
        "c.name AS category, a.name AS account "
        "FROM Transactions t "
        "JOIN Accounts a ON a.account_id = t.account_id "
        "JOIN Categories c ON c.category_id = t.category_id "
        "WHERE a.user_id = %(user_id)s "
        "ORDER BY t.date DESC, t.transaction_id DESC LIMIT 5",
        params,
    )
    accounts = fetch_all(
        "SELECT name, type, balance FROM Accounts "
        "WHERE user_id = %(user_id)s ORDER BY balance DESC LIMIT 5",
        params,
    )
    return render_template(
        "dashboard/home.html", totals=totals, recent=recent, trend=trend,
        top=top, categories=categories, budgets=budgets, goals=goals,
        upcoming=upcoming, latest=latest, accounts=accounts, today=today,
        last_days=LAST_DAYS, upcoming_days=UPCOMING_DAYS,
    )
