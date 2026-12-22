-- CRUD demo: BudgetMembers, Contributions (Safa Oguzhan Disbudak).
-- Raw SQL, run with psql:
--     psql -d commoncents -f crud/safa_budgetmembers_contributions.sql
-- Everything runs in one transaction and is rolled back at the end, so the
-- database is not changed. The demo creates its own two users and budget.
-- In Flask the same statements run with named parameters; here the
-- :psql_variables (set with \gset) stand in for them.
-- "0 rows" in the comments means the rule refused the change; Flask shows
-- that case as a form error (NFR-02).
-- The Flask pages that run these statements are in contributions.py
-- (contributions and member roles) and budgets.py (invite, remove, leave).
BEGIN;

-- ---------- Setup: two demo users and their shared budget ----------
INSERT INTO Users (username, email, password_hash)
VALUES ('demo.owner',  'demo.owner@example.com',  'hash-placeholder'),
       ('demo.friend', 'demo.friend@example.com', 'hash-placeholder');
SELECT user_id AS owner_id  FROM Users WHERE username = 'demo.owner'  \gset
SELECT user_id AS friend_id FROM Users WHERE username = 'demo.friend' \gset

INSERT INTO SharedBudgets (owner_id, name, total_limit, start_date, end_date)
VALUES (:owner_id, 'Demo Flat', 2000, '2026-12-01', '2027-05-31')
RETURNING budget_id \gset

-- =========================== BudgetMembers ===========================

-- Every membership change first locks the budget row, so two requests
-- cannot change the same budget's members at the same time (for example
-- two Budget Managers demoting each other).
SELECT budget_id FROM SharedBudgets WHERE budget_id = :budget_id FOR UPDATE;

-- CREATE: the creator joins as the first Budget Manager (same DB
-- transaction as "Create a shared budget", FR-04).
INSERT INTO BudgetMembers (budget_id, user_id, role)
VALUES (:budget_id, :owner_id, 'Budget Manager')
RETURNING budget_id, user_id, role, joined_at, is_active;

-- CREATE: invite a member by username (only a Budget Manager may do this;
-- checked in Flask). Admins and closed accounts are never invited. A former
-- member's row is re-activated instead of inserting a duplicate key.
-- 0 rows = unknown username, Admin/closed account or already a member.
INSERT INTO BudgetMembers (budget_id, user_id, role)
SELECT :budget_id, u.user_id, 'Regular'
FROM Users u
WHERE u.username = 'demo.friend' AND u.role = 'User' AND u.is_active
ON CONFLICT (budget_id, user_id) DO UPDATE
    SET is_active = TRUE, role = 'Regular', joined_at = CURRENT_TIMESTAMP
    WHERE BudgetMembers.is_active = FALSE
RETURNING budget_id, user_id, role, is_active;

-- READ: active members with username and role, Budget Managers first.
SELECT u.username, bm.role, bm.joined_at
FROM BudgetMembers bm
JOIN Users u ON u.user_id = bm.user_id
WHERE bm.budget_id = :budget_id AND bm.is_active
ORDER BY CASE WHEN bm.role = 'Budget Manager' THEN 0 ELSE 1 END,
         bm.joined_at;

-- UPDATE: change a member's role. Promoting an active member is allowed.
UPDATE BudgetMembers
SET role = 'Budget Manager'
WHERE budget_id = :budget_id AND user_id = :friend_id AND is_active
RETURNING user_id, role;

-- UPDATE: demoting is allowed only if another active Budget Manager stays.
-- demo.owner can be demoted now, because demo.friend is a Budget Manager.
UPDATE BudgetMembers bm
SET role = 'Regular'
WHERE bm.budget_id = :budget_id AND bm.user_id = :owner_id AND bm.is_active
  AND EXISTS (SELECT 1 FROM BudgetMembers other
              WHERE other.budget_id = bm.budget_id
                AND other.user_id <> bm.user_id
                AND other.role = 'Budget Manager' AND other.is_active)
RETURNING user_id, role;

-- The same statement for the last active Budget Manager: 0 rows.
UPDATE BudgetMembers bm
SET role = 'Regular'
WHERE bm.budget_id = :budget_id AND bm.user_id = :friend_id AND bm.is_active
  AND EXISTS (SELECT 1 FROM BudgetMembers other
              WHERE other.budget_id = bm.budget_id
                AND other.user_id <> bm.user_id
                AND other.role = 'Budget Manager' AND other.is_active)
RETURNING user_id, role;

-- =========================== Contributions ===========================

-- CREATE: add a contribution (FR-09). INSERT ... SELECT from BudgetMembers
-- writes the row only if the user is an active member of the budget and
-- the date is inside the budget period. 0 rows = one of these is not true.
INSERT INTO Contributions (budget_id, user_id, amount, date)
SELECT bm.budget_id, bm.user_id, 400.00, DATE '2026-12-01'
FROM BudgetMembers bm
JOIN SharedBudgets b ON b.budget_id = bm.budget_id
WHERE bm.budget_id = :budget_id AND bm.user_id = :owner_id AND bm.is_active
  AND DATE '2026-12-01' BETWEEN b.start_date AND b.end_date
RETURNING contribution_id AS first_id \gset

INSERT INTO Contributions (budget_id, user_id, amount, date)
SELECT bm.budget_id, bm.user_id, 150.00, DATE '2026-12-02'
FROM BudgetMembers bm
JOIN SharedBudgets b ON b.budget_id = bm.budget_id
WHERE bm.budget_id = :budget_id AND bm.user_id = :owner_id AND bm.is_active
  AND DATE '2026-12-02' BETWEEN b.start_date AND b.end_date
RETURNING contribution_id AS second_id \gset

INSERT INTO Contributions (budget_id, user_id, amount, date)
SELECT bm.budget_id, bm.user_id, 300.00, DATE '2026-12-02'
FROM BudgetMembers bm
JOIN SharedBudgets b ON b.budget_id = bm.budget_id
WHERE bm.budget_id = :budget_id AND bm.user_id = :friend_id AND bm.is_active
  AND DATE '2026-12-02' BETWEEN b.start_date AND b.end_date
RETURNING contribution_id, user_id, amount, date;

-- A date before the budget starts (2026-12-01) is refused: 0 rows.
INSERT INTO Contributions (budget_id, user_id, amount, date)
SELECT bm.budget_id, bm.user_id, 50.00, DATE '2026-11-30'
FROM BudgetMembers bm
JOIN SharedBudgets b ON b.budget_id = bm.budget_id
WHERE bm.budget_id = :budget_id AND bm.user_id = :friend_id AND bm.is_active
  AND DATE '2026-11-30' BETWEEN b.start_date AND b.end_date
RETURNING contribution_id;

-- CHECK (amount > 0) rejects a zero or negative amount: this ERROR is
-- expected. The savepoint keeps the demo transaction usable.
SAVEPOINT bad_amount;
INSERT INTO Contributions (budget_id, user_id, amount)
VALUES (:budget_id, :friend_id, -50);
ROLLBACK TO SAVEPOINT bad_amount;

-- READ: the budget's contributions, newest first.
SELECT c.contribution_id, u.username, c.amount, c.date
FROM Contributions c
JOIN Users u ON u.user_id = c.user_id
WHERE c.budget_id = :budget_id
ORDER BY c.date DESC, c.contribution_id DESC;

-- UPDATE: edit your own contribution, only while you are an active member.
UPDATE Contributions c
SET amount = 450.00, date = DATE '2026-12-02'
WHERE c.contribution_id = :first_id AND c.user_id = :owner_id
  AND EXISTS (SELECT 1 FROM BudgetMembers bm
              WHERE bm.budget_id = c.budget_id AND bm.user_id = c.user_id
                AND bm.is_active)
RETURNING contribution_id, amount, date;

-- Someone else's contribution cannot be edited: 0 rows.
UPDATE Contributions c
SET amount = 1.00
WHERE c.contribution_id = :first_id AND c.user_id = :friend_id
  AND EXISTS (SELECT 1 FROM BudgetMembers bm
              WHERE bm.budget_id = c.budget_id AND bm.user_id = c.user_id
                AND bm.is_active)
RETURNING contribution_id;

-- DELETE: delete your own contribution (same ownership and membership check).
DELETE FROM Contributions c
WHERE c.contribution_id = :second_id AND c.user_id = :owner_id
  AND EXISTS (SELECT 1 FROM BudgetMembers bm
              WHERE bm.budget_id = c.budget_id AND bm.user_id = c.user_id
                AND bm.is_active)
RETURNING contribution_id;

-- READ: each member's total; the full ranked version with shares is Q-09
-- (queries/q09_contribution_totals.sql).
SELECT u.username,
       COUNT(c.contribution_id)   AS contributions,
       COALESCE(SUM(c.amount), 0) AS total
FROM BudgetMembers bm
JOIN Users u              ON u.user_id = bm.user_id
LEFT JOIN Contributions c ON c.budget_id = bm.budget_id
                         AND c.user_id = bm.user_id
WHERE bm.budget_id = :budget_id
GROUP BY u.username
ORDER BY total DESC;

-- ============== BudgetMembers: leave / remove (soft delete) ==============

-- DELETE (soft): a member leaves, or a Budget Manager removes them. The row
-- is kept with is_active = FALSE, so their contributions stay in the
-- budget's history. The last active Budget Manager cannot leave (0 rows).
UPDATE BudgetMembers bm
SET is_active = FALSE
WHERE bm.budget_id = :budget_id AND bm.user_id = :owner_id AND bm.is_active
  AND (bm.role = 'Regular'
       OR EXISTS (SELECT 1 FROM BudgetMembers other
                  WHERE other.budget_id = bm.budget_id
                    AND other.user_id <> bm.user_id
                    AND other.role = 'Budget Manager' AND other.is_active))
RETURNING user_id, role, is_active;

-- demo.friend is now the last active Budget Manager: 0 rows.
UPDATE BudgetMembers bm
SET is_active = FALSE
WHERE bm.budget_id = :budget_id AND bm.user_id = :friend_id AND bm.is_active
  AND (bm.role = 'Regular'
       OR EXISTS (SELECT 1 FROM BudgetMembers other
                  WHERE other.budget_id = bm.budget_id
                    AND other.user_id <> bm.user_id
                    AND other.role = 'Budget Manager' AND other.is_active))
RETURNING user_id, role, is_active;

-- A former member can no longer add a contribution: 0 rows ...
INSERT INTO Contributions (budget_id, user_id, amount, date)
SELECT bm.budget_id, bm.user_id, 99.00, DATE '2026-12-02'
FROM BudgetMembers bm
JOIN SharedBudgets b ON b.budget_id = bm.budget_id
WHERE bm.budget_id = :budget_id AND bm.user_id = :owner_id AND bm.is_active
  AND DATE '2026-12-02' BETWEEN b.start_date AND b.end_date
RETURNING contribution_id;

-- ... but their earlier contribution is still in the history.
SELECT u.username, bm.is_active AS active_member, c.amount, c.date
FROM Contributions c
JOIN Users u          ON u.user_id = c.user_id
JOIN BudgetMembers bm ON bm.budget_id = c.budget_id
                     AND bm.user_id = c.user_id
WHERE c.budget_id = :budget_id
ORDER BY c.date, c.contribution_id;

-- Inviting a former member again re-activates the same row (ON CONFLICT).
INSERT INTO BudgetMembers (budget_id, user_id, role)
SELECT :budget_id, u.user_id, 'Regular'
FROM Users u
WHERE u.username = 'demo.owner' AND u.role = 'User' AND u.is_active
ON CONFLICT (budget_id, user_id) DO UPDATE
    SET is_active = TRUE, role = 'Regular', joined_at = CURRENT_TIMESTAMP
    WHERE BudgetMembers.is_active = FALSE
RETURNING budget_id, user_id, role, is_active;

ROLLBACK;
