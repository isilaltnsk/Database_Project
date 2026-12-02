# Milestone 3 Work Plan (due Dec 11)

| Week | Goal | Owner(s) |
|---|---|---|
| Nov 30 - Dec 4 | TA meeting: schema, sample data, Flask + raw SQL, CRUD demos, query progress | everyone |
| Dec 1 - 5 | Auth: register / login / logout, session, role checks (Admin, Budget Manager, User); base templates | Işıl |
| Dec 1 - 5 | Flask CRUD pages for own tables (forms + parametrized SQL, input validation) | each member |
| Dec 5 - 8 | Complex queries Q-01 ... Q-10 wired to pages (tables/charts), checked against sample data | each member (2 queries each) |
| Dec 5 - 8 | Transactions: balance update atomic with transaction row; daily job for recurring payments | Arda, Semih |
| Dec 8 - 9 | NFR checks: scale x10 data (`populate.py --scale 10`), `EXPLAIN ANALYZE` on slow queries, indexes | Semih, Selim |
| Dec 9 - 10 | `flake8` 0 errors, manual test of every page, fix bugs, update README / ER diagram if schema changed | Arda (flake8), all |
| Dec 10 - 11 | Final submission check, everyone's commits visible, tag release | Işıl |

Rules: each member commits own work from own account; commit at least weekly; no secrets in the repo.

## Per-member scope

| Member | Tables | CRUD + queries |
|---|---|---|
| Işıl Altınışık | Users, SharedBudgets | `crud/isil_*`, Q-01, Q-02 |
| Mehmet Arda Öncel | Transactions, Categories | `crud/arda_*`, Q-03, Q-04 |
| Ahmet Selim Şahintürk | Accounts, FinancialGoals | `crud/selim_*`, Q-05, Q-06 |
| Semih Tutuş | SpendingLimits, RecurringPayments | `crud/semih_*`, Q-07, Q-08 |
| Safa Oğuzhan Dişbudak | BudgetMembers, Contributions | `crud/safa_*`, Q-09, Q-10 |
