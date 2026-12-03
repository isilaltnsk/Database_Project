-- ---------------------------------------------------------------------
-- G01 - CREATE: Create a savings goal
-- Parameters: (name, target_amount, current_amount, deadline, session_user_id, account_id)
-- UNIQUE (account_id) refjects a second goal for the same account (I am
-- hesitant on changing this)
-- Schema checks target_amount > 0 AND current_amount >= 0
-- ---------------------------------------------------------------------

INSERT INTO FinancialGoals(user_id, account_id, name, target_amount, current_amount, deadline)
SELECT a.user_id, a.account_id, %s, %s, %s, %s
FROM Accounts AS a
WHERE a.user_id = %s
  AND a.account_id = %s
  AND a.type = 'savings'
RETURNING goal_id, user_id, account_id, name,
          target_amount, current_amount, deadline;

-- ---------------------------------------------------------------------
-- G02 - READ: Track goal progress
-- Parameters: (session_user_id)
-- Progress can be more than %100 when the target_amount is exceeded
-- ---------------------------------------------------------------------

SELECT g.goal_id,
       g.account_id,
       a.name AS account_name,
       g.name AS goal_name,
       g.target_amount,
       g.current_amount,
       g.deadline,
       ROUND(g.current_amount * 100.0 / g.target_amount, 2) AS progress_pct
FROM FinancialGoals AS g
JOIN Accounts AS a ON a.account_id = g.account_id
WHERE g.user_id = %s
ORDER BY g.deadline ASC, g.goal_id ASC;

-- ---------------------------------------------------------------------
-- G03 - UPDATE: Update saved amount/goal
-- Parameters: (new_name, new_target_amount, new_current_amount, new_deadline, goal_id, session_user_id)
-- The CHECK constraints reject invalid amounts, the app should validate too
-- ---------------------------------------------------------------------

UPDATE FinancialGoals
SET name = %s,
    target_amount = %s,
    current_amount = %s,
    deadline = %s
WHERE goal_id = %s
  AND user_id = %s
RETURNING goal_id, account_id, name, target_amount,
          current_amount, deadline;

-- ---------------------------------------------------------------------
-- G04 - DELETE: Cancel a goal
-- Parameters: (goal_id, session_user_id)
-- ---------------------------------------------------------------------

DELETE FROM FinancialGoals
WHERE goal_id = %s
  AND user_id = %s
RETURNING goal_id, account_id, name;