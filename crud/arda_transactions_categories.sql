-- CRUD demo: Transactions, Categories (Mehmet Arda Oncel).
-- Raw SQL, run with psql:
--     psql -d commoncents -f crud/arda_transactions_categories.sql
-- Everything runs in one transaction and is rolled back at the end.
--
-- Shows FR-03: every write to Transactions changes Accounts.balance in the
-- SAME database transaction (the insert/update/delete and the balance move
-- succeed or fail together), so a stored balance can never drift away from the
-- transaction history. FR-05/FR-11: the user manages their own categories.
BEGIN;

-- ---------- Setup: demo user, account and a shared default category ----------
INSERT INTO Users (username, email, password_hash)
VALUES ('arda.demo', 'arda.demo@example.com', 'hash-placeholder')
RETURNING user_id AS usr_id \gset

INSERT INTO Accounts (user_id, name, type, balance)
VALUES (:usr_id, 'Demo Wallet', 'cash', 1000.00)
RETURNING account_id AS acc_id \gset

INSERT INTO Categories (name, is_default, user_id)
VALUES ('Demo Salary', TRUE, NULL)
RETURNING category_id AS income_cat \gset

-- =============================== Categories ===============================

-- CREATE (FR-05): user adds their own custom category (is_default = FALSE,
-- user_id set -- enforced by chk_categories_owner).
INSERT INTO Categories (name, is_default, user_id)
VALUES ('Demo Groceries', FALSE, :usr_id)
RETURNING category_id AS exp_cat \gset

-- READ: categories this user can use (shared defaults + their own).
SELECT category_id, name,
       CASE WHEN is_default THEN 'default' ELSE 'custom' END AS kind
FROM Categories
WHERE is_default OR user_id = :usr_id
ORDER BY is_default DESC, name;

-- UPDATE: user renames their own custom category; the WHERE user_id guard
-- means shared defaults can never be renamed this way.
UPDATE Categories
SET name = 'Demo Food'
WHERE category_id = :exp_cat AND user_id = :usr_id
RETURNING category_id, name;

-- ============================= Transactions =============================
-- Each write pairs the Transactions row with the matching Accounts.balance
-- change -- this is the atomic money handling of FR-03.

-- CREATE income (FR-03): record income, balance rises in the same transaction.
INSERT INTO Transactions (account_id, category_id, amount, date, type, description)
VALUES (:acc_id, :income_cat, 500.00, CURRENT_DATE, 'income', 'Demo paycheck')
RETURNING transaction_id AS income_tx \gset

UPDATE Accounts SET balance = balance + 500.00
WHERE account_id = :acc_id
RETURNING account_id, balance;      -- 1000.00 + 500.00 = 1500.00

-- CREATE expense (FR-03): record an expense, balance falls in the same
-- transaction.
INSERT INTO Transactions (account_id, category_id, amount, date, type, description)
VALUES (:acc_id, :exp_cat, 200.00, CURRENT_DATE, 'expense', 'Demo shopping')
RETURNING transaction_id AS expense_tx \gset

UPDATE Accounts SET balance = balance - 200.00
WHERE account_id = :acc_id
RETURNING account_id, balance;      -- 1500.00 - 200.00 = 1300.00

-- READ: the user's transactions with account and category names.
SELECT t.transaction_id, t.date, t.type, c.name AS category,
       t.amount, t.description
FROM Transactions t
JOIN Accounts a   ON a.account_id = t.account_id
JOIN Categories c ON c.category_id = t.category_id
WHERE a.user_id = :usr_id
ORDER BY t.date, t.transaction_id;

-- UPDATE (FR-03): correct the expense amount (200 -> 250). The balance moves
-- by the difference only, so it stays consistent. The balance step runs first,
-- while Transactions.amount still holds the old value.
UPDATE Accounts a
SET balance = a.balance - (250.00 - t.amount)
FROM Transactions t
WHERE t.transaction_id = :expense_tx
  AND a.account_id = t.account_id
  AND a.user_id = :usr_id
RETURNING a.account_id, a.balance;  -- 1300.00 - (250-200) = 1250.00

UPDATE Transactions
SET amount = 250.00
WHERE transaction_id = :expense_tx
RETURNING transaction_id, amount;

-- DELETE (FR-03): remove the expense and return its amount to the balance,
-- both in the same transaction so nothing is lost.
UPDATE Accounts a
SET balance = a.balance + t.amount
FROM Transactions t
WHERE t.transaction_id = :expense_tx
  AND a.account_id = t.account_id
  AND a.user_id = :usr_id
RETURNING a.account_id, a.balance;  -- 1250.00 + 250.00 = 1500.00

DELETE FROM Transactions
WHERE transaction_id = :expense_tx
RETURNING transaction_id;

-- DELETE (Categories): the custom category is now unused and can be removed.
-- A category still referenced by a transaction is blocked by the FK
-- (Transactions.category_id ... ON DELETE NO ACTION), protecting history.
DELETE FROM Categories
WHERE category_id = :exp_cat AND user_id = :usr_id
RETURNING category_id;

ROLLBACK;
