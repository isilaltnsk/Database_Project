-- CRUD demo: FinancialGoals (Ahmet Selim Sahinturk, FR-06). Raw SQL, psql:
--     psql -d commoncents -f crud/aselim_financialgoals.sql
-- Everything runs in one transaction and is rolled back at the end.
-- The Flask pages in routes/goals.py use the same statements.
--
-- The saved amount is not a column of FinancialGoals: it is the balance of
-- the linked savings account (see Q-05).
BEGIN;

-- ---------- Setup: demo user with a savings and a cash account ----------
INSERT INTO Users (username, email, password_hash)
VALUES ('aselim.demo', 'aselim.demo@example.com', 'hash-placeholder')
RETURNING user_id AS usr_id \gset

INSERT INTO Accounts (user_id, name, type, balance)
VALUES (:usr_id, 'Demo Savings', 'savings', 2500.00)
RETURNING account_id AS sav_id \gset

INSERT INTO Accounts (user_id, name, type, balance)
VALUES (:usr_id, 'Demo Cash', 'cash', 200.00)
RETURNING account_id AS cash_id \gset

-- ---------------------------------------------------------------------
-- G01 - CREATE: a goal for an own savings account. INSERT ... SELECT
-- inserts nothing for a foreign or non-savings account; UNIQUE (account_id)
-- rejects a second goal on the same account.
-- ---------------------------------------------------------------------
INSERT INTO FinancialGoals (user_id, account_id, name, target_amount, deadline)
SELECT a.user_id, a.account_id, 'Demo Laptop', 10000.00, CURRENT_DATE + 180
FROM Accounts AS a
WHERE a.account_id = :sav_id AND a.user_id = :usr_id AND a.type = 'savings'
RETURNING goal_id AS goal_id \gset

-- The cash account is not a savings account: 0 rows are inserted.
INSERT INTO FinancialGoals (user_id, account_id, name, target_amount, deadline)
SELECT a.user_id, a.account_id, 'Demo Wrong', 500.00, CURRENT_DATE + 180
FROM Accounts AS a
WHERE a.account_id = :cash_id AND a.user_id = :usr_id AND a.type = 'savings'
RETURNING goal_id, name;

-- ---------------------------------------------------------------------
-- G02 - READ: goal progress (Q-05 is the full version).
-- ---------------------------------------------------------------------
SELECT g.goal_id, a.name AS account_name, g.name AS goal_name,
       a.balance AS saved_amount, g.target_amount, g.deadline,
       ROUND(a.balance * 100 / g.target_amount, 2) AS progress_pct
FROM FinancialGoals AS g
JOIN Accounts AS a ON a.account_id = g.account_id
WHERE g.user_id = :usr_id
ORDER BY g.deadline, g.goal_id;

-- ---------------------------------------------------------------------
-- G03 - UPDATE: change the name, target or deadline of an own goal.
-- ---------------------------------------------------------------------
UPDATE FinancialGoals
SET name = 'Demo New Laptop', target_amount = 12500.00,
    deadline = CURRENT_DATE + 365
WHERE goal_id = :goal_id AND user_id = :usr_id
RETURNING goal_id, name, target_amount, deadline;

-- ---------------------------------------------------------------------
-- G04 - DELETE: cancel a goal. The savings account and its money stay.
-- ---------------------------------------------------------------------
DELETE FROM FinancialGoals
WHERE goal_id = :goal_id AND user_id = :usr_id
RETURNING goal_id, name;

SELECT account_id, name, balance FROM Accounts WHERE account_id = :sav_id;

ROLLBACK;
