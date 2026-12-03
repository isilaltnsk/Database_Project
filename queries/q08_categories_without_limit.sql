-- Q-08 Categories without a limit (owner: Semih Tutus)
-- For one shared budget: list every category that already has expense
-- transactions in this budget but does not yet have a row in SpendingLimits,
-- together with its expense count, total spent and share of the budget's
-- total_limit. Uses a NOT EXISTS anti-join so the Budget Manager can spot
-- unguarded categories and set limits for them (FR-08, FR-12).
-- Runs via /queries/q08_categories_without_limit?budget_id=N.
-- Params: budget_id
SELECT b.budget_id,
       b.name                                            AS budget_name,
       c.category_id,
       c.name                                            AS category,
       COUNT(t.transaction_id)                           AS expense_count,
       SUM(t.amount)                                     AS total_spent,
       b.total_limit                                     AS budget_limit,
       ROUND(SUM(t.amount) * 100 / b.total_limit, 1)     AS share_of_budget_limit
FROM Transactions t
JOIN SharedBudgets b ON b.budget_id = t.budget_id
JOIN Categories c    ON c.category_id = t.category_id
WHERE t.budget_id = %(budget_id)s
  AND t.type = 'expense'
  AND NOT EXISTS (
      SELECT 1
      FROM SpendingLimits sl
      WHERE sl.budget_id = t.budget_id
        AND sl.category_id = t.category_id
  )
GROUP BY b.budget_id, b.name, b.total_limit, c.category_id, c.name
ORDER BY total_spent DESC, c.name;
