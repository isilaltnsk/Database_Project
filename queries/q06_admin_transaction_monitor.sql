SELECT
    t.transaction_id,
    u.user_id,
    u.username,
    a.name AS account_name,
    c.name AS category_name,
    sb.name AS shared_budget_name,
    t.amount,
    t.type,
    t.date,
    t.description

FROM Transactions AS t

JOIN Accounts AS a
    ON t.account_id = a.account_id

JOIN Users AS u
    ON t.account_id = u.account_id

JOIN Categories AS c
    ON t.category_id = c.category_id

LEFT JOIN SharedBudgets AS sb
    ON t.budget_id = sb.budget_id

WHERE
    (
        %(date_from)s::date IS NULL
        OR t.date >= %(date_from)s::date
    )
    AND (
        %(date_to)s::date IS NULL
        OR t.date <= %(date_to)s::date
    )
    AND (
        %(filter_user_id)s::int IS NULL
        OR u.user_id = %(filter_user_id)s::int
    )
    AND (
        %(category_id)s::int IS NULL
        OR c.category_id = %(category_id)s::int
    )
    AND (
        %(min_amount)s::numeric IS NULL
        OR t.amount >= %(min_amount)s::numeric
    )
    AND (
        %(max_amount)s::numeric IS NULL
        OR t.amount <= %(max_amount)s::numeric
    )

ORDER BY
    t.date DESC,
    t.transaction_id DESC

LIMIT %(limit)s

OFFSET %(offset)s;