SELECT
    a.name AS account_name,
    fg.goal_id,
    fg.name AS goal_name,
    fg.current_amount,
    fg.target_amount,
    fg.deadline,

    ROUND(
        (fg.current_amount / fg.target_amount) *  100,
        2
    ) AS progress_percentage,

    GREATEST(
        fg.target_amount - fg.current_amount,
        0
    ) AS remaining_amount,

    GREATEST(
        fg.deadline - CURRENT_DATE,
        0
    ) AS days_left,

    CASE
        WHEN fg.current_amount >= fg.target_amount THEN 0
        WHEN fg.deadline <= CURRENT_DATE THEN NULL
        ELSE ROUND(
            (fg.target_amount - fg.current_amount) /
            CEIL((fg.deadline - CURRENT_DATE) / 30.0),
            2
        )
    END AS needed_monthly_savings,

    CASE
        WHEN fg.current_amount >= fg.target_amount THEN 'Completed'
        WHEN fg.deadline < CURRENT_DATE THEN 'Expired'
        WHEN fg.deadline - CURRENT_DATE <= 30 THEN 'Pending'
        ELSE 'In progress'
    END AS goal_status

FROM FinancialGoals AS fg

JOIN Accounts AS a
    ON fg.account_id = a.account_id
    AND fg.user_id = a.user_id

WHERE fg.user_id = %(filter_user_id)s

ORDER BY
    CASE
        WHEN fg.deadline - CURRENT_DATE <= 30 AND fg.deadline - CURRENT_DATE > 0 THEN 1
        WHEN fg.deadline < CURRENT_DATE THEN 2
        WHEN fg.current_amount >= fg.target_amount THEN 3
        ELSE 4
    END,
    fg.deadline,
    fg.goal_id;