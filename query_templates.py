"""
Safe, parameterised SQL templates for every supported finance metric.
No raw SQL is ever constructed from user input — only params are substituted.
"""

# ---------------------------------------------------------------------------
# P&L / Revenue
# ---------------------------------------------------------------------------

REVENUE_BY_PERIOD = """
SELECT
    period,
    SUM(credit_amount - debit_amount) AS revenue
FROM fact_gl_entries
WHERE tenant_id = %s
  AND account_code LIKE '4%%'          -- revenue accounts
  AND period BETWEEN %s AND %s
GROUP BY period
ORDER BY period;
"""

GROSS_MARGIN_BY_PERIOD = """
WITH rev AS (
    SELECT period, SUM(credit_amount - debit_amount) AS revenue
    FROM fact_gl_entries
    WHERE tenant_id = %s AND account_code LIKE '4%%'
      AND period BETWEEN %s AND %s
    GROUP BY period
),
cogs AS (
    SELECT period, SUM(debit_amount - credit_amount) AS cogs
    FROM fact_gl_entries
    WHERE tenant_id = %s AND account_code LIKE '5%%'
      AND period BETWEEN %s AND %s
    GROUP BY period
)
SELECT r.period,
       r.revenue,
       COALESCE(c.cogs, 0) AS cogs,
       r.revenue - COALESCE(c.cogs, 0) AS gross_profit,
       ROUND(
           (r.revenue - COALESCE(c.cogs, 0)) / NULLIF(r.revenue, 0) * 100,
           2
       ) AS gross_margin_pct
FROM rev r
LEFT JOIN cogs c USING (period)
ORDER BY r.period;
"""

EXPENSE_BY_CATEGORY = """
SELECT
    a.account_name,
    g.period,
    SUM(g.debit_amount - g.credit_amount) AS amount
FROM fact_gl_entries g
JOIN dim_accounts a ON a.tenant_id = g.tenant_id AND a.account_code = g.account_code
WHERE g.tenant_id = %s
  AND a.account_type = 'expense'
  AND g.period BETWEEN %s AND %s
GROUP BY a.account_name, g.period
ORDER BY g.period, amount DESC;
"""

# ---------------------------------------------------------------------------
# Cash Flow
# ---------------------------------------------------------------------------

CASH_BALANCE_TREND = """
SELECT
    DATE_TRUNC('month', txn_date)::DATE AS month,
    SUM(credit_amount - debit_amount) AS net_cash_flow,
    SUM(SUM(credit_amount - debit_amount)) OVER (
        ORDER BY 1
    ) AS running_balance
FROM fact_bank_txns
WHERE tenant_id = %s
  AND txn_date BETWEEN %s AND %s
GROUP BY 1
ORDER BY 1;
"""

BURN_RATE = """
SELECT
    AVG(monthly_spend) AS avg_monthly_burn,
    MAX(cash_balance) AS current_cash,
    MAX(cash_balance) / NULLIF(AVG(monthly_spend), 0) AS runway_months
FROM (
    SELECT
        DATE_TRUNC('month', txn_date) AS month,
        SUM(debit_amount) AS monthly_spend,
        LAST_VALUE(balance) OVER (
            PARTITION BY DATE_TRUNC('month', txn_date)
            ORDER BY txn_date
            ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING
        ) AS cash_balance
    FROM fact_bank_txns
    WHERE tenant_id = %s
      AND txn_date >= NOW() - INTERVAL '6 months'
    GROUP BY DATE_TRUNC('month', txn_date), txn_date, balance
) t;
"""

# ---------------------------------------------------------------------------
# Accounts Receivable
# ---------------------------------------------------------------------------

AR_AGING = """
SELECT
    CASE
        WHEN NOW()::DATE - due_date <= 30  THEN '0-30 days'
        WHEN NOW()::DATE - due_date <= 60  THEN '31-60 days'
        WHEN NOW()::DATE - due_date <= 90  THEN '61-90 days'
        ELSE '90+ days'
    END AS aging_bucket,
    COUNT(*) AS invoice_count,
    SUM(total_amount - paid_amount) AS outstanding
FROM fact_invoices
WHERE tenant_id = %s
  AND status IN ('sent','partial','overdue')
  AND invoice_date >= %s
GROUP BY 1
ORDER BY MIN(NOW()::DATE - due_date);
"""

TOP_OVERDUE_CUSTOMERS = """
SELECT
    c.customer_name,
    COUNT(i.id) AS overdue_invoices,
    SUM(i.total_amount - i.paid_amount) AS total_overdue,
    MAX(NOW()::DATE - i.due_date) AS max_days_overdue
FROM fact_invoices i
JOIN dim_customers c ON c.id = i.customer_id
WHERE i.tenant_id = %s
  AND i.status IN ('sent','partial','overdue')
  AND i.due_date < NOW()::DATE
GROUP BY c.customer_name
ORDER BY total_overdue DESC
LIMIT %s;
"""

# ---------------------------------------------------------------------------
# Accounts Payable
# ---------------------------------------------------------------------------

AP_AGING = """
SELECT
    CASE
        WHEN due_date - NOW()::DATE >= 30 THEN 'Due in 30+ days'
        WHEN due_date - NOW()::DATE >= 0  THEN 'Due within 30 days'
        WHEN NOW()::DATE - due_date <= 30 THEN 'Overdue 0-30 days'
        ELSE 'Overdue 30+ days'
    END AS bucket,
    COUNT(*) AS bill_count,
    SUM(total_amount - paid_amount) AS outstanding
FROM fact_bills
WHERE tenant_id = %s
  AND status IN ('received','approved','partial')
  AND bill_date >= %s
GROUP BY 1;
"""

# ---------------------------------------------------------------------------
# Payroll
# ---------------------------------------------------------------------------

PAYROLL_TREND = """
SELECT
    period,
    employee_count,
    gross_salaries,
    taxes,
    benefits,
    net_payroll
FROM fact_payroll
WHERE tenant_id = %s
  AND period BETWEEN %s AND %s
ORDER BY period;
"""

PAYROLL_TO_REVENUE_RATIO = """
WITH payroll AS (
    SELECT period, SUM(gross_salaries) AS payroll_cost
    FROM fact_payroll
    WHERE tenant_id = %s AND period BETWEEN %s AND %s
    GROUP BY period
),
revenue AS (
    SELECT period, SUM(credit_amount - debit_amount) AS revenue
    FROM fact_gl_entries
    WHERE tenant_id = %s AND account_code LIKE '4%%'
      AND period BETWEEN %s AND %s
    GROUP BY period
)
SELECT p.period,
       p.payroll_cost,
       r.revenue,
       ROUND(p.payroll_cost / NULLIF(r.revenue, 0) * 100, 2) AS payroll_pct_revenue
FROM payroll p
LEFT JOIN revenue r USING (period)
ORDER BY p.period;
"""

# ---------------------------------------------------------------------------
# Anomaly detection queries (used by nightly job)
# ---------------------------------------------------------------------------

SPEND_SPIKE_CHECK = """
WITH monthly AS (
    SELECT
        DATE_TRUNC('month', entry_date) AS month,
        account_code,
        SUM(debit_amount) AS spend
    FROM fact_gl_entries
    WHERE tenant_id = %s
      AND entry_date >= NOW() - INTERVAL '7 months'
    GROUP BY 1, 2
),
stats AS (
    SELECT
        account_code,
        AVG(spend) AS avg_spend,
        STDDEV(spend) AS stddev_spend,
        MAX(month) AS latest_month
    FROM monthly
    GROUP BY account_code
)
SELECT
    m.account_code,
    a.account_name,
    m.spend AS current_spend,
    s.avg_spend,
    ROUND((m.spend - s.avg_spend) / NULLIF(s.stddev_spend, 0), 2) AS z_score,
    ROUND((m.spend - s.avg_spend) / NULLIF(s.avg_spend, 0) * 100, 2) AS delta_pct
FROM monthly m
JOIN stats s USING (account_code)
JOIN dim_accounts a ON a.tenant_id = %s AND a.account_code = m.account_code
WHERE m.month = s.latest_month
  AND s.stddev_spend > 0
  AND (m.spend - s.avg_spend) / NULLIF(s.stddev_spend, 0) > 2
ORDER BY z_score DESC
LIMIT 10;
"""

DELAYED_COLLECTIONS_CHECK = """
SELECT
    c.customer_name,
    COUNT(i.id) AS overdue_count,
    SUM(i.total_amount - i.paid_amount) AS total_at_risk
FROM fact_invoices i
JOIN dim_customers c ON c.id = i.customer_id
WHERE i.tenant_id = %s
  AND i.status IN ('sent','partial','overdue')
  AND i.due_date < NOW()::DATE - INTERVAL '30 days'
GROUP BY c.customer_name
HAVING SUM(i.total_amount - i.paid_amount) > %s
ORDER BY total_at_risk DESC;
"""
