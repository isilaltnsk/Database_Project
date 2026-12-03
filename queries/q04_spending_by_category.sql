-- Q-04 Spending history by category (owner: Mehmet Arda Oncel)
-- For the logged-in user over the given date range: every category they spent
-- on, with the number of expenses, total and average spent, first and last
-- expense dates, the category's share of the user's total spending and its
-- spending rank. Only expense transactions are counted. A window SUM over the
-- whole result gives each category's percentage share and RANK() orders the
-- biggest spenders first (FR-05 / FR-11 spending-history analysis).
-- Params: user_id, date_from, date_to
SELECT c.category_id,
       c.name                                               AS category,
       CASE WHEN c.is_default THEN 'default' ELSE 'custom' END AS category_type,
       COUNT(*)                                             AS expense_count,
       SUM(t.amount)                                        AS total_spent,
       ROUND(AVG(t.amount), 2)                              AS avg_expense,
       MIN(t.date)                                          AS first_expense,
       MAX(t.date)                                          AS last_expense,
       ROUND(SUM(t.amount) * 100
             / NULLIF(SUM(SUM(t.amount)) OVER (), 0), 1)    AS share_percent,
       RANK() OVER (ORDER BY SUM(t.amount) DESC)            AS spending_rank
FROM Transactions t
JOIN Accounts a   ON a.account_id = t.account_id
JOIN Categories c ON c.category_id = t.category_id
WHERE a.user_id = %(user_id)s
  AND t.type = 'expense'
  AND t.date >= %(date_from)s
  AND t.date <= %(date_to)s
GROUP BY c.category_id, c.name, c.is_default
ORDER BY total_spent DESC, c.name;
