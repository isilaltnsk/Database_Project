# Milestone 3 Work Plan (due Dec 11, 2026)

Team CommonCents. Every member owns the functional (FR) and non-functional (NFR)
requirements assigned to them in the Milestone 1 proposal (Section 9) and the roles
listed there. This plan only schedules that work; it does not move any ownership.

## Schedule

| Dates | Goal | Owner(s) |
|---|---|---|
| Dec 3 - 4 | TA meeting. Every member's raw-SQL CRUD file and own queries are on GitHub from their own account; Q-05 and Q-06 fixed. | everyone |
| Dec 4 - 5 | Base layout: shared Jinja templates, responsive CSS (360 px - 1920 px), form error messages (NFR-02). Other members build their pages on it. | Safa |
| Dec 4 - 6 | Authentication: register, login, logout, session, `/login` and `/register` as the only public pages, role checks (Admin, Budget Manager, User), password hashing (FR-01, NFR-01). | Işıl |
| Dec 4 - 7 | Flask pages for each member's own tables: forms, parametrized raw SQL, input validation (see per-member scope). | each member |
| Dec 6 - 8 | Own two complex queries wired to pages (tables or charts) and checked against the sample data. | each member |
| Dec 7 - 8 | Atomic money handling: transaction row and account balance in one DB transaction with rollback (FR-03, FR-07, NFR-06). | Arda (code), Semih (daily job), Selim (reliability tests) |
| Dec 8 - 9 | NFR checks: 2-second timing of the complex queries and `EXPLAIN ANALYZE` / indexes (NFR-03, Selim); scale x10 data with `populate.py --scale 10` (NFR-05, Semih); `flake8` with 0 errors (NFR-04, Arda); SQL-injection and password review (NFR-01, Işıl); responsive and error-message check on all pages (NFR-02, Safa). | per NFR owner |
| Dec 9 - 10 | Everyone manually tests every page, fixes bugs; README and ER diagram updated if the schema changed. | all; README: Arda; ER diagram and schema: Selim |
| Dec 10 - 11 | Final check: every member's commits visible on GitHub, no secrets in the repo, tag the release, submit. | Işıl (submits), all |

Rules: each member commits their own work from their own account; commit at least
weekly (NFR-04); no secrets in the repository (`.env` stays local).

## Per-member scope

| Member | Role (Milestone 1) | Tables | FR / NFR | Raw-SQL CRUD and queries | Milestone 3 work |
|---|---|---|---|---|---|
| Işıl Altınışık | Team Lead & Auth/Security Owner | Users, SharedBudgets | FR-01, FR-04 / NFR-01 | `crud/isil_*`, Q-01, Q-02 | Authentication and sessions, role checks, profile update and account closing, shared-budget create/edit/delete and member invitation pages, Q-01 and Q-02 pages, security review, final submission |
| Mehmet Arda Öncel | Core Transactions & Query/Code Quality Lead | Transactions, Categories | FR-03, FR-05, FR-11 / NFR-04 | `crud/arda_*`, Q-03, Q-04 | Transaction pages (balance updated in the same DB transaction), category pages, spending-history analysis with Q-03 and Q-04, `flake8`, README |
| Ahmet Selim Şahintürk | Database Architect & Performance/Reliability Owner | Accounts, FinancialGoals | FR-02, FR-06, FR-10 / NFR-03, NFR-06 | `crud/selim_*`, Q-05, Q-06 | Account pages, goal pages with progress (Q-05), Admin transaction monitor (Q-06) and default-category management, query timing and indexes, rollback tests, schema and ER diagram upkeep |
| Semih Tutuş | Spending Controls & Recurring Payments Lead | SpendingLimits, RecurringPayments | FR-07, FR-08 / NFR-05 | `crud/semih_*`, Q-07, Q-08 | Recurring-payment pages and the daily job (Q-07 in one DB transaction), spending-limit pages (Budget Manager only), Q-08 page, x10 data scale test |
| Safa Oğuzhan Dişbudak | Shared Budget Collaboration & UX Lead | BudgetMembers, Contributions | FR-09, FR-12 / NFR-02 | `crud/safa_*`, Q-09, Q-10 | Base templates and responsive layout, contribution pages with member totals (Q-09), budget-vs-limit page with exceeded-limit warning (Q-10), usability check of all pages |

## Workload balance

Each member has: their own tables' pages, two complex queries, at least one NFR, and
one shared task (authentication, base templates, flake8 and README, schema upkeep and
timing tests, scale test). Selim holds two NFRs as in Milestone 1, so Arda writes the
transaction code for FR-03 and Semih the daily job, while Selim tests that nothing is
lost on errors.
