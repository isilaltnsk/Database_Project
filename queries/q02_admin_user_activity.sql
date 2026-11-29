-- Q-02 Admin user activity overview (owner: Isil Altinisik)
-- Admin report: per user, number of accounts, transactions, budgets owned
-- and last activity; users with no transactions are included.
SELECT u.user_id,
       u.username,
       u.is_active,
       COUNT(DISTINCT a.account_id)      AS accounts,
       COUNT(t.transaction_id)           AS transactions,
       (SELECT COUNT(*) FROM SharedBudgets sb
         WHERE sb.owner_id = u.user_id)  AS budgets_owned,
       MAX(t.date)                       AS last_transaction
FROM Users u
LEFT JOIN Accounts a     ON a.user_id = u.user_id
LEFT JOIN Transactions t ON t.account_id = a.account_id
WHERE u.role = 'User'
GROUP BY u.user_id, u.username, u.is_active
ORDER BY transactions DESC, u.username;
