# CommonCents – Personal Finance & Shared Budget Tracker

**BBF 302E Database Systems · Fall 2026 · Term Project**
Team: **CommonCents** · Course section: 12495

CommonCents is a web application (Flask + PostgreSQL, raw SQL only) for managing personal finances and shared budgets. Users track income and expenses across their own accounts, set savings goals and recurring payments, and create shared budgets with other people (roommates, couples, families) with category spending limits, member contributions and budget-vs-limit tracking.

## Team

| Member | Role in the team | Tables | Functional req. | Non-functional req. |
|---|---|---|---|---|
| Işıl Altınışık (team leader) | Team Lead, Auth/Security & Transactions Owner | Users, SharedBudgets, Transactions, Categories | FR-01, FR-03, FR-04, FR-05, FR-11 | NFR-01 |
| Ahmet Selim Şahintürk | Database Architect & Performance/Reliability Owner | Accounts, FinancialGoals | FR-02, FR-06, FR-10 | NFR-03, NFR-06 |
| Semih Tutuş | Spending Controls, Recurring Payments & Quality/Scale Lead | SpendingLimits, RecurringPayments | FR-07, FR-08 | NFR-04, NFR-05 |
| Safa Oğuzhan Dişbudak | Shared Budget Collaboration & UX Lead | BudgetMembers, Contributions | FR-09, FR-12 | NFR-02 |

> **Team update:** Mehmet Arda Öncel left the group before Milestone 4. His initial Milestone 2/3 artifacts (`crud/arda_transactions_categories.sql`, `queries/q03_monthly_income_expense.sql`, `queries/q04_spending_by_category.sql`) remain in the repository; the Milestone 4 completion of `FR-03`, `FR-05`, `FR-11` and `NFR-04` was taken over by Işıl Altınışık and Semih Tutuş.

## Features (scope)

- Registration, login/logout, session-based authentication, roles (**Admin**, **Budget Manager**, **User**)
- Admin: user activity overview, deactivate/reactivate users, read-only transaction monitor, default categories
- Personal accounts (cash, bank, credit card, savings) and income/expense transactions with automatic balance updates
- Default and custom categories
- Savings goals with progress tracking
- Recurring payments recorded automatically by a daily job
- Shared budgets: members, roles, category spending limits, contributions
- Spending-history analysis (by month and category, personal and per shared budget) and budget-vs-limit tracking
- Budget Managers can correct or delete any expense booked on their shared budget (balances stay consistent)

**Out of scope:** real bank/payment connections, multiple currencies, investment tracking, mobile app, e-mail notifications.

## Technology stack

| Part | Choice |
|---|---|
| DBMS | PostgreSQL (SQLite is not used) |
| Web framework | Flask (Python) with Jinja templates |
| Database driver | psycopg2 – **raw SQL only, no ORM** |
| Authentication | Session-based (`/login`, `/register`) |
| Sample data | Python script using the Faker library |

## Repository contents

```
.
├── README.md
├── schema.sql            # PostgreSQL schema - 10 tables, constraints, indexes
├── populate.py           # sample-data generator (repeatable, --scale N)
├── app.py, db.py         # Flask app (blueprints) + raw-SQL helper (psycopg2)
├── auth.py               # register, login, profile, close account, CSRF, roles
├── dashboard.py          # home page after login (balances, trends, budgets, goals)
├── budgets.py            # shared budgets and members (FR-04, Q-01)
├── admin_users.py        # admin user activity (Q-02), deactivate/reactivate
├── transactions.py       # transactions, categories, reports, shared-budget expenses (FR-03, FR-05, FR-11)
├── contributions.py      # contributions, roles, budget vs limit (FR-09, FR-12)
├── spending_limits.py    # spending limits per budget (FR-08, Q-08)
├── recurring.py, run_recurring_job.py   # recurring payments, daily job Q-07
├── routes/               # accounts, goals, admin monitor (FR-02, FR-06, FR-10)
├── templates/, static/   # Jinja2 pages and CSS
├── requirements.txt, .env.example, .flake8
├── queries/              # complex queries Q-01 ... Q-10 (raw SQL)
├── crud/                 # per-member raw-SQL CRUD demos (one file each)
├── tests/                # constraint checks, feature tests, NFR-03/05 scripts
└── docs/
    ├── BBF302E_Milestone1_Proposal.pdf
    ├── BBF302E_Milestone2_CommonCents.docx   # ER diagram & data model
    ├── ER_Diagram.png                        # Chen-notation ER diagram
    └── WORK_PLAN_M3.md                       # plan for Milestone 3
```

## Database

The data model has 10 related tables: `Users`, `Accounts`, `Categories`, `Transactions`, `SharedBudgets`, `BudgetMembers`, `SpendingLimits`, `Contributions`, `FinancialGoals`, `RecurringPayments`. The Milestone 2 baseline design (initial ER diagram, cardinality tables, column-level schemas, CRUD plan and query plan) is archived in [`docs/BBF302E_Milestone2_CommonCents.docx`](docs/BBF302E_Milestone2_CommonCents.docx); the final implemented schema is in [`schema.sql`](schema.sql) and the Milestone 4 report.

![ER diagram](docs/ER_Diagram.png)

### Setup and run

Requires PostgreSQL 13+ and Python 3.10+.

```bash
createdb commoncents
psql -d commoncents -f schema.sql          # (re)creates all tables

python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                        # Windows: copy .env.example .env; then edit the DB password

python populate.py                          # ~5,000 transactions; --scale 10 for NFR-05
flask --app app run                         # http://127.0.0.1:5000/login
```

Log in as `admin` (Admin) or as any sample user; all sample users share the
demo password below. Admin-only JSON URLs (log in as `admin` first):
`/db-check`, `/users`, `/stats`, `/queries/q03_monthly_income_expense?user_id=4`.
The daily recurring-payment job (Q-07) runs from the Admin page
`/recurring/admin/job` or with `flask --app app run-recurring`.
CRUD demos (rolled back at the end): `psql -d commoncents -f crud/<file>.sql`.
Sample users share the demo password `Password123!`.

`schema.sql` drops and recreates all tables, so re-running it resets the database (development only).

### Revision note

The ER diagram in `docs/` was redrawn in Chen notation (entities, attributes, relationships with cardinalities) after Milestone 2; the relational schema was refined at the same time (soft deletion via `is_active`, `ON DELETE RESTRICT` on user and account references, composite FK for goal/account ownership). In Milestone 4 the derivable column `FinancialGoals.current_amount` was removed: a goal's saved amount is the balance of its linked savings account (Q-05, shown as a dashed derived attribute `saved_amount` in `docs/ER_Diagram.png`). The final design is documented in the Milestone 4 report.

## Team working rules

- Every member works in this shared repository and commits **their own work with their own GitHub account**. The only exception: Mehmet Arda Öncel's remaining Milestone 4 tasks (shared-budget expenses, transaction editing and filters, category rename, and test/lint hardening) were completed by Işıl Altınışık and Semih Tutuş; this is stated in those commit messages and in the final report.
- Commit at least once a week, with clear commit messages that describe the change.
- All queries are written in raw SQL with parametrized inputs; the code must pass `flake8` with 0 errors.
- Secrets (passwords, `.env` files) are never committed.
- Run `git pull` before starting work to avoid conflicts.

## Milestones

| Milestone | Content | Status |
|---|---|---|
| 1 | Project proposal and group formation | Done |
| 2 | ER diagram and data model design | Done (`docs/`, `schema.sql`) |
| 3 | Database queries and web app development | Done |
| 4 | Demo, presentation and documentation | Done (code freeze 22 Dec 2026) |
