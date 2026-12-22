-- CRUD demo: Accounts (Ahmet Selim Sahinturk, FR-02). Raw SQL, run with psql:
--     psql -d commoncents -f crud/aselim_accounts.sql
-- Everything runs in one transaction and is rolled back at the end.
-- The Flask pages in routes/accounts.py use the same statements.
BEGIN;

-- ---------- Setup: demo user and category ----------
INSERT INTO Users (username, email, password_hash)
VALUES ('aselim.demo', 'aselim.demo@example.com', 'hash-placeholder')
RETURNING user_id AS usr_id \gset

INSERT INTO Categories (name, is_default, user_id)
VALUES ('Demo Food', FALSE, :usr_id)
RETURNING category_id AS cat_id \gset

-- ---------------------------------------------------------------------
-- A01 - CREATE: accounts with an opening balance.
-- account_id and created_at are filled in by the database.
-- ---------------------------------------------------------------------
INSERT INTO Accounts (user_id, name, type, balance)
VALUES (:usr_id, 'Demo Bank', 'bank', 1500.00)
RETURNING account_id AS bank_id \gset

INSERT INTO Accounts (user_id, name, type, balance)
VALUES (:usr_id, 'Demo Cash', 'cash', 200.00)
RETURNING account_id AS cash_id \gset

-- ---------------------------------------------------------------------
-- A02 - READ: the user's accounts with balances, newest first.
-- ---------------------------------------------------------------------
SELECT account_id, name, type, balance, created_at
FROM Accounts
WHERE user_id = :usr_id
ORDER BY created_at DESC, account_id DESC;

-- ---------------------------------------------------------------------
-- A03 - UPDATE: rename an account. The user_id condition means a user can
-- never rename an account of somebody else.
-- ---------------------------------------------------------------------
UPDATE Accounts
SET name = 'Demo Main Bank'
WHERE account_id = :bank_id AND user_id = :usr_id
RETURNING account_id, name, type, balance;

-- ---------------------------------------------------------------------
-- A04 - DELETE: only an account without transactions, goal or recurring
-- payments, so no financial record is lost (NFR-06).
-- ---------------------------------------------------------------------
INSERT INTO Transactions (account_id, category_id, amount, type)
VALUES (:bank_id, :cat_id, 50.00, 'expense');

-- The bank account now has a transaction: 0 rows are deleted.
DELETE FROM Accounts AS a
WHERE a.account_id = :bank_id AND a.user_id = :usr_id
  AND NOT EXISTS (SELECT 1 FROM Transactions AS t
                  WHERE t.account_id = a.account_id)
  AND NOT EXISTS (SELECT 1 FROM FinancialGoals AS fg
                  WHERE fg.account_id = a.account_id)
  AND NOT EXISTS (SELECT 1 FROM RecurringPayments AS rp
                  WHERE rp.account_id = a.account_id)
RETURNING a.account_id, a.name;

-- The cash account is unused: 1 row is deleted.
DELETE FROM Accounts AS a
WHERE a.account_id = :cash_id AND a.user_id = :usr_id
  AND NOT EXISTS (SELECT 1 FROM Transactions AS t
                  WHERE t.account_id = a.account_id)
  AND NOT EXISTS (SELECT 1 FROM FinancialGoals AS fg
                  WHERE fg.account_id = a.account_id)
  AND NOT EXISTS (SELECT 1 FROM RecurringPayments AS rp
                  WHERE rp.account_id = a.account_id)
RETURNING a.account_id, a.name;

ROLLBACK;
