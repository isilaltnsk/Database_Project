-- ---------------------------------------------------------------------
-- A01 - CREATE: Create an account (FR-02)
-- Adds a new account created by a User
-- account_id is auto_increment
-- created_at is set at current time stamp by default
-- ---------------------------------------------------------------------

INSERT INTO Accounts(user_id, name, type, balance)
VALUES (%s, %s, %s, %s)
RETURNING account_id, user_id, name, type, balance, created_at

-- ---------------------------------------------------------------------
-- A02 - READ: List accounts with balances (FR-02)
-- Lists the logged in User's accounts
-- Lists the accounts from newest to oldest, with account_id in descending
-- order between accounts created at the same time stamp
-- ---------------------------------------------------------------------

SELECT account_id, name, type, balance, created_at
FROM Accounts
WHERE user_id = %s
ORDER BY created_at DESC;

-- ---------------------------------------------------------------------
-- A03 - UPDATE: Rename an account (FR-02)
-- Rename an account of the logged in User
-- specified by the User.
-- ---------------------------------------------------------------------

UPDATE Accounts
SET name = %s
WHERE user_id = %s AND account_id = %s
RETURNING account_id, name, type, balance;

-- ---------------------------------------------------------------------
-- A04 - DELETE: Delete an account (FR-02)
-- Delete an account ONLY IF no record of that account exists in tables:
-- Transactions, FinancialGoals, RecurringPayments
-- This is for keeping the records reliable
-- ---------------------------------------------------------------------

DELETE FROM Accounts AS a
WHERE a.user_id = %s
  AND a.account_id = %s
  AND NOT EXISTS (
    SELECT 1 FROM Transactions AS t WHERE t.account_id = a.account_id
  )
  AND NOT EXISTS (
    SELECT 1 FROM FinancialGoals AS fg WHERE fg.account_id = a.account_id
  )
  AND NOT EXISTS (
    SELECT 1 FROM RecurringPayments AS rp WHERE rp.account_id = a.account_id
  )
RETURNING a.account_id, a.name;