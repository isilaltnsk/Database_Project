-- Q-09 Contribution totals per member (owner: Safa Oguzhan Disbudak)
-- For one shared budget: every member (current and former), how many
-- contributions they made, their total, their share of all contributions
-- and their rank. Members without contributions are listed with 0.
-- Former members keep their rows (BudgetMembers.is_active = FALSE), so
-- their contributions still count in the budget's history.
-- Params: budget_id
-- Used by: contributions page, /budgets/<id>/contributions (contributions.py)
SELECT bm.user_id,
       u.username,
       bm.role,
       bm.is_active                                   AS active_member,
       COUNT(c.contribution_id)                       AS contributions,
       COALESCE(SUM(c.amount), 0)                     AS total_contributed,
       COALESCE(ROUND(COALESCE(SUM(c.amount), 0) * 100
                      / NULLIF(SUM(SUM(c.amount)) OVER (), 0), 1), 0)
                                                      AS share_percent,
       RANK() OVER (ORDER BY COALESCE(SUM(c.amount), 0) DESC)
                                                      AS contribution_rank
FROM BudgetMembers bm
JOIN Users u              ON u.user_id = bm.user_id
LEFT JOIN Contributions c ON c.budget_id = bm.budget_id
                         AND c.user_id = bm.user_id
WHERE bm.budget_id = %(budget_id)s
GROUP BY bm.user_id, u.username, bm.role, bm.is_active
ORDER BY contribution_rank, u.username;
