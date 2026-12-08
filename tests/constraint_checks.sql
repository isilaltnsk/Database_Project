-- Constraint verification for Milestone 3 (report Section 3.3).
-- Run:  psql -q -U postgres -d commoncents -f tests/constraint_checks.sql
-- Every test below must be REJECTED by the database (an ERROR line is the
-- expected result). Each test runs in a SAVEPOINT and the whole script ends
-- with ROLLBACK, so no test data is left in the database.
-- The last two tests show referential actions (they must SUCCEED).

\set ON_ERROR_STOP off
\pset pager off
BEGIN;

\echo '--- T01 Users.role CHECK: role must be User or Admin'
SAVEPOINT t;
INSERT INTO Users (username, email, password_hash, role)
VALUES ('t01', 't01@example.com', 'x', 'Manager');
ROLLBACK TO t;

\echo '--- T02 Users.username UNIQUE'
SAVEPOINT t;
INSERT INTO Users (username, email, password_hash)
SELECT username, 't02@example.com', 'x' FROM Users LIMIT 1;
ROLLBACK TO t;

\echo '--- T03 SharedBudgets.owner_id FK: nonexistent owner'
SAVEPOINT t;
INSERT INTO SharedBudgets (owner_id, name, total_limit, start_date, end_date)
VALUES (999999, 'T03', 100, '2026-12-01', '2027-01-01');
ROLLBACK TO t;

\echo '--- T04 SharedBudgets.total_limit CHECK: must be > 0'
SAVEPOINT t;
INSERT INTO SharedBudgets (owner_id, name, total_limit, start_date, end_date)
VALUES ((SELECT MIN(user_id) FROM Users), 'T04', -5, '2026-12-01', '2027-01-01');
ROLLBACK TO t;

\echo '--- T05 SharedBudgets dates CHECK: end_date must be after start_date'
SAVEPOINT t;
INSERT INTO SharedBudgets (owner_id, name, total_limit, start_date, end_date)
VALUES ((SELECT MIN(user_id) FROM Users), 'T05', 100, '2027-01-01', '2026-12-01');
ROLLBACK TO t;

\echo '--- T06 Users ON DELETE RESTRICT: a user who has accounts/budgets cannot be deleted'
SAVEPOINT t;
DELETE FROM Users WHERE user_id = (SELECT owner_id FROM SharedBudgets LIMIT 1);
ROLLBACK TO t;

\echo '--- T07 Transactions.amount CHECK: must be > 0'
SAVEPOINT t;
INSERT INTO Transactions (account_id, category_id, amount, type)
VALUES ((SELECT MIN(account_id) FROM Accounts),
        (SELECT MIN(category_id) FROM Categories), -10, 'expense');
ROLLBACK TO t;

\echo '--- T08 Transactions rule: only expenses can be linked to a shared budget'
SAVEPOINT t;
INSERT INTO Transactions (account_id, category_id, budget_id, amount, type)
VALUES ((SELECT MIN(account_id) FROM Accounts),
        (SELECT MIN(category_id) FROM Categories),
        (SELECT MIN(budget_id) FROM SharedBudgets), 10, 'income');
ROLLBACK TO t;

\echo '--- T09 Accounts ON DELETE RESTRICT: an account with transactions cannot be deleted'
SAVEPOINT t;
DELETE FROM Accounts
WHERE account_id = (SELECT account_id FROM Transactions LIMIT 1);
ROLLBACK TO t;

\echo '--- T10 Categories: default category names are unique'
SAVEPOINT t;
INSERT INTO Categories (name, is_default, user_id)
SELECT name, TRUE, NULL FROM Categories WHERE is_default LIMIT 1;
ROLLBACK TO t;

\echo '--- T11 BudgetMembers: one membership row per (budget, user)'
SAVEPOINT t;
INSERT INTO BudgetMembers (budget_id, user_id)
SELECT budget_id, user_id FROM BudgetMembers LIMIT 1;
ROLLBACK TO t;

\echo '--- T12 FinancialGoals composite FK: goal owner must own the account'
SAVEPOINT t;
INSERT INTO FinancialGoals (user_id, account_id, name, target_amount, deadline)
SELECT (SELECT MIN(u.user_id) FROM Users u WHERE u.user_id <> a.user_id),
       a.account_id, 'T12', 100, '2027-12-31'
FROM Accounts a LEFT JOIN FinancialGoals g ON g.account_id = a.account_id
WHERE g.goal_id IS NULL LIMIT 1;
ROLLBACK TO t;

\echo '--- T13 SpendingLimits UNIQUE (budget_id, category_id)'
SAVEPOINT t;
INSERT INTO SpendingLimits (budget_id, category_id, max_amount)
SELECT budget_id, category_id, 1 FROM SpendingLimits LIMIT 1;
ROLLBACK TO t;

\echo '--- T14 (must succeed) Deleting a budget cascades to members, limits and contributions'
SAVEPOINT t;
SELECT budget_id AS test_budget FROM SharedBudgets ORDER BY budget_id LIMIT 1 \gset
SELECT (SELECT COUNT(*) FROM BudgetMembers  WHERE budget_id = :test_budget) AS members_before,
       (SELECT COUNT(*) FROM SpendingLimits WHERE budget_id = :test_budget) AS limits_before,
       (SELECT COUNT(*) FROM Contributions  WHERE budget_id = :test_budget) AS contributions_before;
DELETE FROM SharedBudgets WHERE budget_id = :test_budget;
SELECT (SELECT COUNT(*) FROM BudgetMembers  WHERE budget_id = :test_budget) AS members_after,
       (SELECT COUNT(*) FROM SpendingLimits WHERE budget_id = :test_budget) AS limits_after,
       (SELECT COUNT(*) FROM Contributions  WHERE budget_id = :test_budget) AS contributions_after;
ROLLBACK TO t;

\echo '--- T15 (must succeed) Deleting a budget keeps its transactions (budget_id becomes NULL)'
SAVEPOINT t;
SELECT budget_id AS test_budget FROM Transactions WHERE budget_id IS NOT NULL LIMIT 1 \gset
SELECT COUNT(*) AS linked_before FROM Transactions WHERE budget_id = :test_budget;
SELECT COUNT(*) AS total_before FROM Transactions;
DELETE FROM SharedBudgets WHERE budget_id = :test_budget;
SELECT COUNT(*) AS total_after FROM Transactions;
SELECT COUNT(*) AS still_linked FROM Transactions WHERE budget_id = :test_budget;
ROLLBACK TO t;

ROLLBACK;
\echo '--- Done: all test data rolled back.'
