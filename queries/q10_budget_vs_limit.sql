-- Q-10 Budget-vs-limit tracking (owner: Safa Oguzhan Disbudak)
-- For one shared budget, one row per category limit: the limit, the amount
-- spent, the remaining amount, the percentage used and a status
-- ('exceeded' over the limit, 'near limit' from 80 percent, else 'ok'),
-- plus the whole budget's spending against its total limit.
-- Spending = expense transactions linked to the budget (budget_id).
-- Params: budget_id
-- Used by: budget-vs-limit page, /budgets/<id>/limits (contributions.py)
SELECT c.name                                         AS category,
       sl.max_amount                                  AS limit_amount,
       COALESCE(s.spent, 0)                           AS spent,
       sl.max_amount - COALESCE(s.spent, 0)           AS remaining,
       ROUND(COALESCE(s.spent, 0) * 100 / sl.max_amount, 1)
                                                      AS used_percent,
       CASE
           WHEN COALESCE(s.spent, 0) > sl.max_amount        THEN 'exceeded'
           WHEN COALESCE(s.spent, 0) >= 0.8 * sl.max_amount THEN 'near limit'
           ELSE 'ok'
       END                                            AS status,
       b.total_limit                                  AS budget_limit,
       total.spent                                    AS budget_spent,
       ROUND(total.spent * 100 / b.total_limit, 1)    AS budget_used_percent
FROM SpendingLimits sl
JOIN SharedBudgets b ON b.budget_id = sl.budget_id
JOIN Categories c    ON c.category_id = sl.category_id
-- spending per category of this budget (pre-aggregated subquery)
LEFT JOIN (SELECT t.category_id, SUM(t.amount) AS spent
             FROM Transactions t
            WHERE t.budget_id = %(budget_id)s
              AND t.type = 'expense'
            GROUP BY t.category_id) s
       ON s.category_id = sl.category_id
-- spending of the whole budget, all categories (one-row subquery)
CROSS JOIN (SELECT COALESCE(SUM(t.amount), 0) AS spent
              FROM Transactions t
             WHERE t.budget_id = %(budget_id)s
               AND t.type = 'expense') total
WHERE sl.budget_id = %(budget_id)s
ORDER BY used_percent DESC, category;
