"""
Seed script — populates finance_bot DB with realistic demo data.
Run once: python seed_data.py

Creates:
  - 1 tenant: Acme Corp
  - Chart of accounts (revenue, COGS, expenses)
  - 2 entities (HQ, West Division)
  - 5 customers, 4 vendors
  - 12 months of GL entries (P&L)
  - 40 invoices (AR) with realistic aging (paid, partial, overdue)
  - 25 bills (AP) with realistic aging
  - 12 months payroll
  - 6 months bank transactions
"""

import random
import sys
import uuid
from datetime import date, timedelta

import psycopg2
import psycopg2.extras

DB_DSN = {
    "host": "localhost",
    "port": 5432,
    "dbname": "finance_bot",
    "user": "ishaan743",
}

random.seed(42)


def connect():
    conn = psycopg2.connect(**DB_DSN)
    conn.autocommit = False
    return conn


def run(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)


def run_batch(conn, sql, rows):
    with conn.cursor() as cur:
        psycopg2.extras.execute_batch(cur, sql, rows, page_size=100)


# ---------------------------------------------------------------------------
# IDs
# ---------------------------------------------------------------------------
TENANT_ID = str(uuid.uuid4())
ENTITY_HQ = str(uuid.uuid4())
ENTITY_WEST = str(uuid.uuid4())

CUSTOMER_IDS = [str(uuid.uuid4()) for _ in range(5)]
VENDOR_IDS = [str(uuid.uuid4()) for _ in range(4)]

CUSTOMERS = [
    ("CUST-001", "Pinnacle Holdings"),
    ("CUST-002", "Blue Ridge Capital"),
    ("CUST-003", "Nexus Technologies"),
    ("CUST-004", "Summit Retail Group"),
    ("CUST-005", "Coastal Ventures"),
]

VENDORS = [
    ("VEND-001", "CloudOps Inc", "infrastructure"),
    ("VEND-002", "Office Supplies Co", "office"),
    ("VEND-003", "Marketing Agency X", "marketing"),
    ("VEND-004", "Talent Partners LLC", "recruitment"),
]

ACCOUNTS = [
    # Revenue
    ("4000", "Product Revenue",      "revenue",  None),
    ("4100", "Service Revenue",      "revenue",  None),
    ("4200", "Consulting Revenue",   "revenue",  None),
    # COGS
    ("5000", "Cost of Goods Sold",   "expense",  None),
    ("5100", "Direct Labour",        "expense",  None),
    # Operating expenses
    ("6000", "Salaries & Wages",     "expense",  None),
    ("6100", "Rent & Facilities",    "expense",  None),
    ("6200", "Cloud Infrastructure", "expense",  None),
    ("6300", "Marketing & Ads",      "expense",  None),
    ("6400", "Office & Supplies",    "expense",  None),
    ("6500", "Professional Services","expense",  None),
    ("6600", "Travel & Meals",       "expense",  None),
    # Assets / liabilities (for bank txns)
    ("1000", "Cash & Bank",          "asset",    None),
    ("1100", "Accounts Receivable",  "asset",    None),
    ("2000", "Accounts Payable",     "liability",None),
]


def months_range(n=12):
    """Return list of (year, month, period_str, first_day, last_day) for last n months."""
    today = date.today()
    result = []

    # Generate n months going backwards from today
    for i in range(n):
        # Calculate month i months ago
        month = today.month - i
        year = today.year
        while month <= 0:
            month += 12
            year -= 1

        # First day of this month
        first_day = date(year, month, 1)

        # Last day of this month
        if month == 12:
            last_day = date(year + 1, 1, 1) - timedelta(days=1)
        else:
            last_day = date(year, month + 1, 1) - timedelta(days=1)

        period = f"{year}-{month:02d}"
        result.append((year, month, period, first_day, last_day))

    # Reverse to get chronological order (oldest to newest)
    return list(reversed(result))


def seed(conn):
    print("Seeding tenant...")
    run(conn, """
        INSERT INTO tenants (id, name, slug, currency, timezone)
        VALUES (%s, 'Acme Corp', 'acme-corp', 'USD', 'America/Toronto')
        ON CONFLICT DO NOTHING
    """, (TENANT_ID,))

    print("Seeding entities...")
    run(conn, """
        INSERT INTO dim_entities (id, tenant_id, entity_name, entity_type)
        VALUES (%s, %s, 'HQ', 'company'), (%s, %s, 'West Division', 'division')
        ON CONFLICT DO NOTHING
    """, (ENTITY_HQ, TENANT_ID, ENTITY_WEST, TENANT_ID))

    print("Seeding accounts...")
    run_batch(conn, """
        INSERT INTO dim_accounts (id, tenant_id, account_code, account_name, account_type, parent_code)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING
    """, [(str(uuid.uuid4()), TENANT_ID, code, name, atype, parent)
          for code, name, atype, parent in ACCOUNTS])

    print("Seeding customers...")
    run_batch(conn, """
        INSERT INTO dim_customers (id, tenant_id, customer_code, customer_name, industry, region)
        VALUES (%s, %s, %s, %s, 'Technology', 'North America')
        ON CONFLICT DO NOTHING
    """, [(cid, TENANT_ID, code, name)
          for (cid, (code, name)) in zip(CUSTOMER_IDS, CUSTOMERS)])

    print("Seeding vendors...")
    run_batch(conn, """
        INSERT INTO dim_vendors (id, tenant_id, vendor_code, vendor_name, category)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT DO NOTHING
    """, [(vid, TENANT_ID, code, name, cat)
          for (vid, (code, name, cat)) in zip(VENDOR_IDS, VENDORS)])

    # -----------------------------------------------------------------------
    # GL entries — 12 months of P&L
    # -----------------------------------------------------------------------
    print("Seeding GL entries...")
    gl_rows = []
    for _, _, period, first_day, last_day in months_range(12):
        # Revenue entries
        for account, base in [("4000", 180_000), ("4100", 95_000), ("4200", 45_000)]:
            amount = base * random.uniform(0.85, 1.25)
            gl_rows.append((
                str(uuid.uuid4()), TENANT_ID,
                first_day + timedelta(days=random.randint(0, 25)),
                period, account, ENTITY_HQ,
                0, round(amount, 2),
                f"Revenue {period}", f"REV-{period}", "erp",
            ))

        # COGS
        for account, base in [("5000", 90_000), ("5100", 35_000)]:
            amount = base * random.uniform(0.88, 1.15)
            gl_rows.append((
                str(uuid.uuid4()), TENANT_ID,
                first_day + timedelta(days=random.randint(0, 25)),
                period, account, ENTITY_HQ,
                round(amount, 2), 0,
                f"COGS {period}", f"COGS-{period}", "erp",
            ))

        # Operating expenses
        expense_map = {
            "6000": (85_000, 0.02),   # salaries — low variance
            "6100": (18_000, 0.0),    # rent — fixed
            "6200": (22_000, 0.10),   # cloud — moderate
            "6300": (15_000, 0.30),   # marketing — high variance
            "6400": (4_000, 0.20),
            "6500": (8_000, 0.25),
            "6600": (3_000, 0.40),
        }
        for account, (base, variance) in expense_map.items():
            amount = base * (1 + random.uniform(-variance, variance))
            gl_rows.append((
                str(uuid.uuid4()), TENANT_ID,
                first_day + timedelta(days=random.randint(0, 25)),
                period, account, ENTITY_HQ,
                round(amount, 2), 0,
                f"Expense {period}", f"EXP-{period}", "erp",
            ))

    run_batch(conn, """
        INSERT INTO fact_gl_entries
            (id, tenant_id, entry_date, period, account_code, entity_id,
             debit_amount, credit_amount, description, reference, source)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, gl_rows)

    # -----------------------------------------------------------------------
    # Invoices (AR) — 40 invoices with realistic aging
    # -----------------------------------------------------------------------
    print("Seeding invoices...")
    invoice_rows = []
    # Ensure realistic mix: paid (early), partial (medium), overdue (old)
    for i in range(40):
        # Mix: 40% recent (paid quickly), 40% medium (partial/aging), 20% old (overdue)
        bucket = random.choices([0, 1, 2], weights=[40, 40, 20])[0]

        if bucket == 0:  # Recent, paid
            inv_date = date.today() - timedelta(days=random.randint(5, 15))
            due_date = inv_date + timedelta(days=30)
            status = "paid"
            paid_pct = 1.0
        elif bucket == 1:  # Medium age, some unpaid
            inv_date = date.today() - timedelta(days=random.randint(30, 75))
            due_date = inv_date + timedelta(days=30)
            status = random.choice(["partial", "sent"])
            paid_pct = random.uniform(0.2, 0.7) if status == "partial" else 0
        else:  # Old, overdue
            inv_date = date.today() - timedelta(days=random.randint(90, 150))
            due_date = inv_date + timedelta(days=30)
            status = "overdue"
            paid_pct = 0

        total = round(random.uniform(8_000, 95_000), 2)
        paid = round(total * paid_pct, 2)

        invoice_rows.append((
            str(uuid.uuid4()), TENANT_ID,
            f"INV-{1000 + i}", inv_date, due_date,
            random.choice(CUSTOMER_IDS), ENTITY_HQ,
            round(total * 0.9, 2), round(total * 0.1, 2), total,
            paid, status, "USD",
        ))

    run_batch(conn, """
        INSERT INTO fact_invoices
            (id, tenant_id, invoice_number, invoice_date, due_date,
             customer_id, entity_id, subtotal, tax_amount, total_amount,
             paid_amount, status, currency)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, invoice_rows)

    # -----------------------------------------------------------------------
    # Bills (AP) — 25 bills with realistic aging
    # -----------------------------------------------------------------------
    print("Seeding bills...")
    bill_rows = []
    for i in range(25):
        # Mix: 60% paid/recent, 25% approved/medium, 15% overdue
        bucket = random.choices([0, 1, 2], weights=[60, 25, 15])[0]

        if bucket == 0:  # Recent, paid
            bill_date = date.today() - timedelta(days=random.randint(5, 20))
            due_date = bill_date + timedelta(days=45)
            status = "paid"
        elif bucket == 1:  # Medium, approved
            bill_date = date.today() - timedelta(days=random.randint(30, 70))
            due_date = bill_date + timedelta(days=45)
            status = "approved"
        else:  # Old, overdue/received
            bill_date = date.today() - timedelta(days=random.randint(80, 130))
            due_date = bill_date + timedelta(days=45)
            status = random.choice(["received", "approved"])

        total = round(random.uniform(3_000, 35_000), 2)
        paid = total if status == "paid" else 0

        bill_rows.append((
            str(uuid.uuid4()), TENANT_ID,
            f"BILL-{2000 + i}", bill_date, due_date,
            random.choice(VENDOR_IDS), ENTITY_HQ,
            round(total * 0.92, 2), round(total * 0.08, 2), total,
            paid, status, "operations", "USD",
        ))

    run_batch(conn, """
        INSERT INTO fact_bills
            (id, tenant_id, bill_number, bill_date, due_date,
             vendor_id, entity_id, subtotal, tax_amount, total_amount,
             paid_amount, status, category, currency)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, bill_rows)

    # -----------------------------------------------------------------------
    # Payroll — 12 months
    # -----------------------------------------------------------------------
    print("Seeding payroll...")
    payroll_rows = []
    for _, _, period, first_day, _ in months_range(12):
        gross = round(85_000 * random.uniform(0.97, 1.03), 2)
        taxes = round(gross * 0.22, 2)
        benefits = round(gross * 0.08, 2)
        payroll_rows.append((
            str(uuid.uuid4()), TENANT_ID, period, ENTITY_HQ,
            random.randint(18, 22), gross, taxes, benefits,
            round(gross - taxes - benefits, 2),
        ))

    run_batch(conn, """
        INSERT INTO fact_payroll
            (id, tenant_id, period, entity_id, employee_count,
             gross_salaries, taxes, benefits, net_payroll)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING
    """, payroll_rows)

    # -----------------------------------------------------------------------
    # Bank transactions — 6 months, ~10 txns/month
    # -----------------------------------------------------------------------
    print("Seeding bank transactions...")
    bank_rows = []
    running_balance = 420_000.0
    for _, _, period, first_day, last_day in months_range(6):
        day = first_day
        while day <= last_day:
            if random.random() < 0.45:
                amount = round(random.uniform(5_000, 95_000), 2)
                is_credit = random.random() < 0.45
                debit = 0 if is_credit else amount
                credit = amount if is_credit else 0
                running_balance += credit - debit
                bank_rows.append((
                    str(uuid.uuid4()), TENANT_ID, day, "1000",
                    "Customer payment" if is_credit else "Vendor payment",
                    debit, credit, round(running_balance, 2),
                    "revenue" if is_credit else "expense",
                    f"REF-{random.randint(10000,99999)}",
                ))
            day += timedelta(days=1)

    run_batch(conn, """
        INSERT INTO fact_bank_txns
            (id, tenant_id, txn_date, account_code, description,
             debit_amount, credit_amount, balance, category, reference)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, bank_rows)

    conn.commit()
    print("\n✓ Seed complete!")
    print(f"  Tenant ID : {TENANT_ID}")
    print(f"  GL entries: {len(gl_rows)}")
    print(f"  Invoices  : {len(invoice_rows)}")
    print(f"  Bills     : {len(bill_rows)}")
    print(f"  Payroll   : {len(payroll_rows)}")
    print(f"  Bank txns : {len(bank_rows)}")
    print(f"\n  Save your TENANT_ID → {TENANT_ID}")
    return TENANT_ID


if __name__ == "__main__":
    conn = connect()
    try:
        tid = seed(conn)
    except Exception as e:
        conn.rollback()
        print(f"ERROR: {e}")
        sys.exit(1)
    finally:
        conn.close()
