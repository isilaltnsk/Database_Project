-- Q-07 Due recurring payments (owner: Semih Tutus)
-- Finds all recurring payments belonging to active users with
-- next_date <= CURRENT_DATE, locks them with FOR UPDATE SKIP LOCKED so
-- concurrent job runs cannot double-process the same payment, and in one
-- atomic statement (NFR-06):
--   1. inserts an expense transaction per due payment into Transactions,
--   2. deducts the aggregated due total per account from Accounts.balance,
--   3. advances RecurringPayments.next_date by one interval according to
--      frequency (if the job missed multiple periods, re-running catches up
--      one period at a time without skipping missed payments).
-- Note: Because this statement mutates data, it is excluded from /queries/<name>;
-- use `flask --app app run-recurring --dry-run` or `run_recurring_job.py --dry-run`
-- for a rolled-back preview, and `/recurring/admin/job` or without `--dry-run` to commit.
-- Params: none (uses CURRENT_DATE)
WITH due AS (
    SELECT rp.recurring_id,
           rp.account_id,
           rp.category_id,
           rp.name,
           rp.amount,
           rp.frequency,
           rp.next_date
    FROM RecurringPayments rp
    JOIN Accounts a ON a.account_id = rp.account_id
    JOIN Users u    ON u.user_id = a.user_id
    WHERE rp.next_date <= CURRENT_DATE
      AND u.is_active = TRUE
    ORDER BY rp.next_date, rp.recurring_id
    FOR UPDATE OF rp SKIP LOCKED
),
inserted_tx AS (
    INSERT INTO Transactions (
        account_id, category_id, budget_id, amount, date, type, description
    )
    SELECT d.account_id,
           d.category_id,
           NULL,
           d.amount,
           d.next_date,
           'expense',
           'Recurring: ' || d.name
    FROM due d
    RETURNING transaction_id, account_id, amount
),
account_totals AS (
    SELECT account_id, SUM(amount) AS total_due
    FROM due
    GROUP BY account_id
),
updated_accounts AS (
    UPDATE Accounts a
    SET balance = a.balance - t.total_due
    FROM account_totals t
    WHERE a.account_id = t.account_id
    RETURNING a.account_id
),
advanced_recurring AS (
    UPDATE RecurringPayments rp
    SET next_date = (
        rp.next_date + CASE rp.frequency
            WHEN 'daily'   THEN INTERVAL '1 day'
            WHEN 'weekly'  THEN INTERVAL '7 days'
            WHEN 'monthly' THEN INTERVAL '1 month'
            WHEN 'yearly'  THEN INTERVAL '1 year'
        END
    )::date
    FROM due d
    WHERE rp.recurring_id = d.recurring_id
    RETURNING rp.recurring_id
)
SELECT (SELECT COUNT(*) FROM inserted_tx)                  AS processed_payments,
       (SELECT COUNT(*) FROM updated_accounts)             AS updated_accounts,
       (SELECT COUNT(*) FROM advanced_recurring)           AS rescheduled_payments,
       COALESCE((SELECT SUM(amount) FROM inserted_tx), 0)  AS total_amount;
