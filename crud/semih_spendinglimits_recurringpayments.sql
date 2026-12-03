-- CRUD demo: SpendingLimits, RecurringPayments (Semih Tutus).
-- Raw SQL, run with psql:
--     psql -d commoncents -f crud/semih_spendinglimits_recurringpayments.sql
-- Everything runs in one transaction and is rolled back at the end.
BEGIN;

-- ---------- Setup: demo users, account, category and budget ----------
INSERT INTO Users (username, email, password_hash)
VALUES ('semih.demo.mgr', 'semih.demo.mgr@example.com', 'hash-placeholder'),
       ('semih.demo.mem', 'semih.demo.mem@example.com', 'hash-placeholder');

SELECT user_id AS mgr_id FROM Users WHERE username = 'semih.demo.mgr' \gset
SELECT user_id AS mem_id FROM Users WHERE username = 'semih.demo.mem' \gset

INSERT INTO Accounts (user_id, name, type, balance)
VALUES (:mgr_id, 'Demo Checking', 'bank', 2000.00)
RETURNING account_id AS mgr_acc_id \gset

INSERT INTO Categories (name, is_default, user_id)
VALUES ('Demo Groceries', TRUE, NULL)
RETURNING category_id AS cat_id \gset

INSERT INTO SharedBudgets (owner_id, name, total_limit, start_date, end_date)
VALUES (:mgr_id, 'Demo Household', 3000.00, DATE '2026-12-01', DATE '2027-05-31')
RETURNING budget_id \gset

INSERT INTO BudgetMembers (budget_id, user_id, role)
VALUES (:budget_id, :mgr_id, 'Budget Manager'),
       (:budget_id, :mem_id, 'Regular');

-- =========================== SpendingLimits ===========================

-- CREATE (FR-08): only an active Budget Manager sets a limit on a default category.
INSERT INTO SpendingLimits (budget_id, category_id, max_amount)
SELECT bm.budget_id, c.category_id, 800.00
FROM BudgetMembers bm
JOIN Categories c ON c.category_id = :cat_id
WHERE bm.budget_id = :budget_id AND bm.user_id = :mgr_id
  AND bm.role = 'Budget Manager' AND bm.is_active AND c.is_default
RETURNING limit_id \gset

-- Regular member cannot set a limit: 0 rows.
INSERT INTO SpendingLimits (budget_id, category_id, max_amount)
SELECT bm.budget_id, c.category_id, 500.00
FROM BudgetMembers bm
JOIN Categories c ON c.category_id = :cat_id
WHERE bm.budget_id = :budget_id AND bm.user_id = :mem_id
  AND bm.role = 'Budget Manager' AND bm.is_active AND c.is_default
RETURNING limit_id;

-- READ: active members view the budget's category limits.
SELECT sl.limit_id, c.name AS category, sl.max_amount
FROM SpendingLimits sl
JOIN Categories c ON c.category_id = sl.category_id
WHERE sl.budget_id = :budget_id
ORDER BY c.name;

-- UPDATE: Budget Manager adjusts the limit.
UPDATE SpendingLimits sl
SET max_amount = 950.00
WHERE sl.limit_id = :limit_id
  AND EXISTS (SELECT 1 FROM BudgetMembers bm
              WHERE bm.budget_id = sl.budget_id AND bm.user_id = :mgr_id
                AND bm.role = 'Budget Manager' AND bm.is_active)
RETURNING limit_id, max_amount;

-- DELETE: Budget Manager removes the limit.
DELETE FROM SpendingLimits sl
WHERE sl.limit_id = :limit_id
  AND EXISTS (SELECT 1 FROM BudgetMembers bm
              WHERE bm.budget_id = sl.budget_id AND bm.user_id = :mgr_id
                AND bm.role = 'Budget Manager' AND bm.is_active)
RETURNING limit_id;

-- ========================= RecurringPayments =========================

-- CREATE (FR-07): user schedules a recurring payment on their own account.
INSERT INTO RecurringPayments (account_id, category_id, name, amount, frequency, next_date)
SELECT a.account_id, c.category_id, 'Demo Internet', 250.00, 'monthly', CURRENT_DATE + 5
FROM Accounts a
JOIN Categories c ON c.category_id = :cat_id
WHERE a.account_id = :mgr_acc_id AND a.user_id = :mgr_id
  AND (c.is_default OR c.user_id = :mgr_id)
RETURNING recurring_id \gset

-- READ: list the user's upcoming payments ordered by next_date.
-- (Processing due payments is in queries/q07_due_recurring_payments.sql.)
SELECT rp.recurring_id, rp.name, a.name AS account, c.name AS category,
       rp.amount, rp.frequency, rp.next_date
FROM RecurringPayments rp
JOIN Accounts a   ON a.account_id = rp.account_id
JOIN Categories c ON c.category_id = rp.category_id
WHERE a.user_id = :mgr_id
ORDER BY rp.next_date;

-- UPDATE: owner changes amount, frequency and next_date.
UPDATE RecurringPayments rp
SET amount = 275.00, frequency = 'weekly', next_date = CURRENT_DATE + 7
FROM Accounts a
WHERE rp.recurring_id = :recurring_id
  AND a.account_id = rp.account_id AND a.user_id = :mgr_id
RETURNING rp.recurring_id, rp.amount, rp.frequency, rp.next_date;

-- DELETE: owner cancels the recurring payment.
DELETE FROM RecurringPayments rp
USING Accounts a
WHERE rp.recurring_id = :recurring_id
  AND a.account_id = rp.account_id AND a.user_id = :mgr_id
RETURNING rp.recurring_id;

ROLLBACK;
