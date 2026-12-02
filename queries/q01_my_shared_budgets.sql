-- Q-01 My shared budgets overview (owner: Isil Altinisik)
-- For the logged-in user: every shared budget they actively belong to, with
-- their role, member count, total contributions, total spent and the share
-- of total_limit used. JOIN on membership + LEFT JOIN to pre-aggregated
-- subqueries (no row multiplication). One row per budget.
-- Params: user_id
SELECT b.budget_id,
       b.name,
       bm.role,
       mc.members,
       b.total_limit,
       COALESCE(c.contributed, 0)                          AS contributed_total,
       COALESCE(s.spent, 0)                                AS spent_total,
       ROUND(COALESCE(s.spent, 0) * 100 / b.total_limit, 1) AS used_percent
FROM SharedBudgets b
JOIN BudgetMembers bm ON bm.budget_id = b.budget_id
                     AND bm.user_id = %(user_id)s
                     AND bm.is_active
JOIN (SELECT budget_id, COUNT(*) AS members
        FROM BudgetMembers
       WHERE is_active
       GROUP BY budget_id) mc ON mc.budget_id = b.budget_id
LEFT JOIN (SELECT budget_id, SUM(amount) AS contributed
             FROM Contributions
            GROUP BY budget_id) c ON c.budget_id = b.budget_id
LEFT JOIN (SELECT budget_id, SUM(amount) AS spent
             FROM Transactions
            WHERE type = 'expense' AND budget_id IS NOT NULL
            GROUP BY budget_id) s ON s.budget_id = b.budget_id
ORDER BY used_percent DESC;
