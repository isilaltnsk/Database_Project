-- Q-03 Monthly income vs expense (owner: Mehmet Arda Oncel)
-- For the logged-in user, one row per calendar month in the given date range:
-- transaction count, total income, total expense, net (income - expense) and a
-- running net balance accumulated across months. Aggregates all of the user's
-- accounts; budget-linked expenses are included (they are still the user's
-- spending). SUM(...) FILTER splits income/expense in a single pass and a window
-- SUM gives the running total (FR-05 spending-history analysis).
-- Params: user_id, date_from, date_to
SELECT to_char(date_trunc('month', t.date), 'YYYY-MM')               AS month,
       COUNT(*)                                                      AS transactions,
       COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'income'), 0)   AS income,
       COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'expense'), 0)  AS expense,
       COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'income'), 0)
         - COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'expense'), 0) AS net,
       SUM(COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'income'), 0)
           - COALESCE(SUM(t.amount) FILTER (WHERE t.type = 'expense'), 0))
         OVER (ORDER BY date_trunc('month', t.date))                 AS running_net
FROM Transactions t
JOIN Accounts a ON a.account_id = t.account_id
WHERE a.user_id = %(user_id)s
  AND t.date >= %(date_from)s
  AND t.date <= %(date_to)s
GROUP BY date_trunc('month', t.date)
ORDER BY month;
