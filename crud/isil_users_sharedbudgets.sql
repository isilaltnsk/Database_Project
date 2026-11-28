-- CRUD demo: Users, SharedBudgets (Isil Altinisik). Raw SQL, run with psql.
-- Everything runs in a transaction and is rolled back at the end.
BEGIN;

-- CREATE
INSERT INTO Users (username, email, password_hash, role)
VALUES ('demo.user', 'demo.user@example.com', 'hash-placeholder', 'User')
RETURNING user_id, username, role, is_active;

INSERT INTO SharedBudgets (owner_id, name, total_limit, start_date, end_date)
VALUES ((SELECT user_id FROM Users WHERE username = 'demo.user'),
        'Demo Budget', 3000, '2026-12-01', '2027-05-31')
RETURNING budget_id, name, total_limit;

-- READ
SELECT b.budget_id, b.name, u.username AS owner, b.total_limit
FROM SharedBudgets b JOIN Users u ON u.user_id = b.owner_id
WHERE b.name = 'Demo Budget';

-- UPDATE
UPDATE SharedBudgets SET total_limit = 3500 WHERE name = 'Demo Budget'
RETURNING budget_id, total_limit;

-- DELETE (budget: hard delete; user: soft delete, never DELETE FROM Users)
DELETE FROM SharedBudgets WHERE name = 'Demo Budget' RETURNING budget_id;
UPDATE Users SET is_active = FALSE WHERE username = 'demo.user'
RETURNING user_id, is_active;

ROLLBACK;
