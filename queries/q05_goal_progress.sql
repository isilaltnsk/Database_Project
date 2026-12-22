-- Q-05 Savings goal progress (owner: Ahmet Selim Sahinturk)
-- Every goal tracks one savings account (1:1). The saved amount is not
-- stored in FinancialGoals: it is the current balance of that account, so
-- progress is always consistent with the account (derived value).
-- Shows progress percent, remaining amount, days left, the monthly saving needed
-- to reach the target and a status. Goals that need attention come first
-- (Pending, Expired, In progress, Completed).
-- Note: do not write a percent sign in these comments, psycopg2 would read
-- it as a parameter placeholder.
-- Params: filter_user_id (one user's goals; NULL = all users, for the Admin)
SELECT
    a.name AS account_name,
    fg.goal_id,
    fg.user_id,
    fg.name AS goal_name,
    GREATEST(a.balance, 0) AS saved_amount,
    fg.target_amount,
    fg.deadline,

    ROUND(
        LEAST(GREATEST(a.balance, 0) / fg.target_amount, 1) * 100,
        2
    ) AS progress_percentage,

    GREATEST(fg.target_amount - GREATEST(a.balance, 0), 0)
        AS remaining_amount,

    GREATEST(fg.deadline - CURRENT_DATE, 0) AS days_left,

    CASE
        WHEN a.balance >= fg.target_amount THEN 0
        WHEN fg.deadline <= CURRENT_DATE THEN NULL
        ELSE ROUND(
            (fg.target_amount - GREATEST(a.balance, 0)) /
            CEIL((fg.deadline - CURRENT_DATE) / 30.0),
            2
        )
    END AS needed_monthly_savings,

    CASE
        WHEN a.balance >= fg.target_amount THEN 'Completed'
        WHEN fg.deadline < CURRENT_DATE THEN 'Expired'
        WHEN fg.deadline - CURRENT_DATE <= 30 THEN 'Pending'
        ELSE 'In progress'
    END AS goal_status

FROM FinancialGoals AS fg

JOIN Accounts AS a
    ON fg.account_id = a.account_id
    AND fg.user_id = a.user_id

WHERE %(filter_user_id)s::INT IS NULL
   OR fg.user_id = %(filter_user_id)s

ORDER BY
    CASE
        WHEN a.balance >= fg.target_amount THEN 4        -- Completed
        WHEN fg.deadline - CURRENT_DATE BETWEEN 0 AND 30 THEN 1  -- Pending
        WHEN fg.deadline < CURRENT_DATE THEN 2           -- Expired
        ELSE 3                                           -- In progress
    END,
    fg.deadline,
    fg.goal_id;
