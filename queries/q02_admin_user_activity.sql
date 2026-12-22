-- Q-02 Admin user activity overview (owner: Isil Altinisik)
-- For every user: number of accounts, transactions, joined budgets and the
-- date of the last transaction; inactive users are flagged. Paged list.
-- The role tells the page which rows get a Deactivate/Reactivate button.
-- Params: min_tx (minimum transactions, 0 = everyone), limit, offset
SELECT u.user_id,
       u.username,
       u.role,
       CASE WHEN u.is_active THEN 'active' ELSE 'INACTIVE' END AS status,
       COUNT(DISTINCT a.account_id)      AS accounts,
       COUNT(DISTINCT t.transaction_id)  AS transactions,
       COUNT(DISTINCT bm.budget_id)      AS joined_budgets,
       MAX(t.date)                       AS last_transaction
FROM Users u
LEFT JOIN Accounts a      ON a.user_id = u.user_id
LEFT JOIN Transactions t  ON t.account_id = a.account_id
LEFT JOIN BudgetMembers bm ON bm.user_id = u.user_id AND bm.is_active
GROUP BY u.user_id, u.username, u.role, u.is_active
HAVING COUNT(DISTINCT t.transaction_id) >= %(min_tx)s
ORDER BY transactions DESC, u.username
LIMIT %(limit)s OFFSET %(offset)s;
