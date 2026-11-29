-- Q-01 My shared budgets overview (owner: Isil Altinisik)
-- For one user: every budget they actively belong to, with their role,
-- member count, total spent, and how much of the total limit is used.
-- Params: user_id
SELECT b.budget_id,
       b.name,
       bm.role,
       b.total_limit,
       (SELECT COUNT(*) FROM BudgetMembers m
         WHERE m.budget_id = b.budget_id AND m.is_active) AS members,
       COALESCE(SUM(t.amount), 0)                         AS total_spent,
       ROUND(COALESCE(SUM(t.amount), 0) * 100 / b.total_limit, 1)
                                                          AS used_percent
FROM SharedBudgets b
JOIN BudgetMembers bm ON bm.budget_id = b.budget_id
                     AND bm.user_id = %(user_id)s
                     AND bm.is_active
LEFT JOIN Transactions t ON t.budget_id = b.budget_id
                        AND t.type = 'expense'
GROUP BY b.budget_id, b.name, bm.role, b.total_limit
ORDER BY used_percent DESC;
