"""Authentication, sessions and profile pages (FR-01, NFR-01).

Every page except /login and /register requires a logged-in user. This is
enforced for the whole app in ``load_user`` below, so other members do not
need to protect their own routes. Use ``@admin_required`` for admin pages.
"""
import re
import secrets
from functools import wraps

import psycopg2.errors
from flask import (Blueprint, abort, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

from db import execute, fetch_all, fetch_one

bp = Blueprint("auth", __name__)

PUBLIC_ENDPOINTS = {"auth.login", "auth.register", "static"}
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.]{3,50}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
HASH_METHOD = "pbkdf2:sha256"
MIN_PASSWORD = 8


def admin_required(view):
    """Allow only users whose Users.role is 'Admin'."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None or g.user["role"] != "Admin":
            abort(403)
        return view(*args, **kwargs)
    return wrapped


def csrf_token():
    """Per-session token that every POST form must send back."""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(16)
    return session["csrf_token"]


def safe_next(target):
    """Only allow redirects to paths inside this site."""
    if (target and target.startswith("/") and not target.startswith("//")
            and "\\" not in target):
        return target
    return None


def home_url():
    if g.user and g.user["role"] == "Admin":
        return url_for("admin_users.users_page")
    return url_for("budgets.list_budgets")


@bp.before_app_request
def load_user():
    """Load the logged-in user, check CSRF and protect every page."""
    g.user = None
    user_id = session.get("user_id")
    if user_id is not None:
        g.user = fetch_one(
            "SELECT user_id, username, email, role FROM Users "
            "WHERE user_id = %(user_id)s AND is_active",
            {"user_id": user_id},
        )
        if g.user is None:  # account closed or deleted: drop the session
            session.clear()
    if request.method == "POST":
        sent = request.form.get("csrf_token", "")
        expected = session.get("csrf_token", "")
        if not expected or not secrets.compare_digest(sent, expected):
            abort(400, "Invalid or missing CSRF token. Reload the page.")
    if g.user is None and request.endpoint not in PUBLIC_ENDPOINTS:
        if request.endpoint is None:  # unknown URL: normal 404
            return None
        target = request.full_path.rstrip("?")
        return redirect(url_for("auth.login", next=target))
    return None


@bp.app_context_processor
def template_globals():
    return {"csrf_token": csrf_token, "current_user": g.get("user")}


def check_user_fields(username, email):
    errors = []
    if not USERNAME_RE.match(username):
        errors.append("Username must be 3-50 characters: letters, digits, "
                      "'_' or '.'.")
    if len(email) > 100 or not EMAIL_RE.match(email):
        errors.append("Enter a valid e-mail address (max 100 characters).")
    return errors


def check_password(password, confirm):
    errors = []
    if len(password) < MIN_PASSWORD:
        errors.append(f"Password must be at least {MIN_PASSWORD} characters.")
    if password != confirm:
        errors.append("The two passwords do not match.")
    return errors


@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user:
        return redirect(home_url())
    errors, values = [], {}
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        values = {"username": username, "email": email}
        errors = check_user_fields(username, email)
        errors += check_password(password, request.form.get("confirm", ""))
        if not errors:
            try:
                execute(
                    "INSERT INTO Users (username, email, password_hash) "
                    "VALUES (%(username)s, %(email)s, %(hash)s)",
                    {"username": username, "email": email,
                     "hash": generate_password_hash(password,
                                                    method=HASH_METHOD)},
                )
            except psycopg2.errors.UniqueViolation:
                errors.append("This username or e-mail is already taken.")
            else:
                flash("Account created. You can log in now.", "success")
                return redirect(url_for("auth.login"))
    return render_template("auth/register.html", errors=errors,
                           values=values)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(home_url())
    errors = []
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        password = request.form.get("password", "")
        user = fetch_one(
            "SELECT user_id, password_hash FROM Users WHERE is_active "
            "AND (username = %(ident)s OR LOWER(email) = LOWER(%(ident)s))",
            {"ident": identifier},
        )
        if user and check_password_hash(user["password_hash"], password):
            session.clear()  # new session after login (no fixation)
            session.permanent = True  # expires after 2 hours (app.py)
            session["user_id"] = user["user_id"]
            g.user = fetch_one(  # needed by home_url() below
                "SELECT user_id, username, email, role FROM Users "
                "WHERE user_id = %(user_id)s", {"user_id": user["user_id"]})
            return redirect(safe_next(request.args.get("next"))
                            or home_url())
        errors.append("Wrong username/e-mail or password.")
    return render_template("auth/login.html", errors=errors)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been logged out.", "success")
    return redirect(url_for("auth.login"))


def current_password_ok(password):
    row = fetch_one("SELECT password_hash FROM Users "
                    "WHERE user_id = %(user_id)s",
                    {"user_id": g.user["user_id"]})
    return bool(row) and check_password_hash(row["password_hash"], password)


@bp.route("/profile", methods=["GET", "POST"])
def profile():
    """Update username, e-mail and (optionally) password."""
    errors = []
    values = {"username": g.user["username"], "email": g.user["email"]}
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        new_password = request.form.get("new_password", "")
        values = {"username": username, "email": email}
        errors = check_user_fields(username, email)
        if new_password:
            errors += check_password(new_password,
                                     request.form.get("confirm", ""))
        if not current_password_ok(request.form.get("password", "")):
            errors.append("Current password is wrong.")
        if not errors:
            new_hash = None
            if new_password:
                new_hash = generate_password_hash(new_password,
                                                  method=HASH_METHOD)
            try:
                execute(
                    "UPDATE Users SET username = %(username)s, "
                    "email = %(email)s, "
                    "password_hash = COALESCE(%(hash)s, password_hash) "
                    "WHERE user_id = %(user_id)s",
                    {"username": username, "email": email, "hash": new_hash,
                     "user_id": g.user["user_id"]},
                )
            except psycopg2.errors.UniqueViolation:
                errors.append("This username or e-mail is already taken.")
            else:
                flash("Profile updated.", "success")
                return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html", errors=errors,
                           values=values)


@bp.route("/profile/close", methods=["POST"])
def close_account():
    """Close the account: soft delete (is_active = FALSE), history kept."""
    if g.user["role"] == "Admin":
        abort(403)
    if not current_password_ok(request.form.get("password", "")):
        flash("Account not closed: the password was wrong.", "error")
        return redirect(url_for("auth.profile"))
    # Milestone 2 rule: the last active Budget Manager of a budget that
    # still has other active members must first make one of them a
    # Budget Manager (Contributions page, "Make manager").
    blocking = fetch_all(
        "SELECT b.name FROM BudgetMembers me "
        "JOIN SharedBudgets b ON b.budget_id = me.budget_id "
        "WHERE me.user_id = %(user_id)s AND me.is_active "
        "AND me.role = 'Budget Manager' "
        "AND NOT EXISTS (SELECT 1 FROM BudgetMembers o "
        "WHERE o.budget_id = me.budget_id AND o.user_id <> me.user_id "
        "AND o.is_active AND o.role = 'Budget Manager') "
        "AND EXISTS (SELECT 1 FROM BudgetMembers o "
        "WHERE o.budget_id = me.budget_id AND o.user_id <> me.user_id "
        "AND o.is_active) ORDER BY b.name",
        {"user_id": g.user["user_id"]},
    )
    if blocking:
        flash("Account not closed: you are the last Budget Manager of "
              + ", ".join(r["name"] for r in blocking)
              + ". Make another member Budget Manager first.", "error")
        return redirect(url_for("auth.profile"))
    # One statement = atomic: the user and all their memberships are
    # deactivated together (nothing is physically deleted).
    execute(
        "WITH closed AS (UPDATE Users SET is_active = FALSE "
        "WHERE user_id = %(user_id)s RETURNING user_id) "
        "UPDATE BudgetMembers SET is_active = FALSE "
        "WHERE user_id IN (SELECT user_id FROM closed)",
        {"user_id": g.user["user_id"]},
    )
    session.clear()
    flash("Your account has been closed.", "success")
    return redirect(url_for("auth.login"))
