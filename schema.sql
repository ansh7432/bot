-- ============================================================================
-- FINANCE CHATBOT - MVP DATABASE SCHEMA
-- Multi-tenant, PostgreSQL + pgvector
-- ============================================================================

-- Enable pgvector for document embeddings
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";

-- ============================================================================
-- TENANTS (Multi-tenant isolation)
-- ============================================================================
CREATE TABLE tenants (
    id          UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    name        TEXT NOT NULL,
    slug        TEXT UNIQUE NOT NULL,
    currency    CHAR(3) NOT NULL DEFAULT 'USD',
    timezone    TEXT NOT NULL DEFAULT 'UTC',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- DIMENSION TABLES
-- ============================================================================

CREATE TABLE dim_accounts (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    account_code    TEXT NOT NULL,
    account_name    TEXT NOT NULL,
    account_type    TEXT NOT NULL CHECK (account_type IN ('asset','liability','equity','revenue','expense')),
    parent_code     TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (tenant_id, account_code)
);

CREATE TABLE dim_entities (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    entity_name     TEXT NOT NULL,
    entity_type     TEXT NOT NULL CHECK (entity_type IN ('company','division','department','project')),
    parent_id       UUID REFERENCES dim_entities(id),
    UNIQUE (tenant_id, entity_name)
);

CREATE TABLE dim_customers (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    customer_code   TEXT NOT NULL,
    customer_name   TEXT NOT NULL,
    industry        TEXT,
    region          TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (tenant_id, customer_code)
);

CREATE TABLE dim_vendors (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    vendor_code     TEXT NOT NULL,
    vendor_name     TEXT NOT NULL,
    category        TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    UNIQUE (tenant_id, vendor_code)
);

-- ============================================================================
-- FACT TABLES
-- ============================================================================

CREATE TABLE fact_gl_entries (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    entry_date      DATE NOT NULL,
    period          TEXT NOT NULL,         -- e.g. '2024-01'
    account_code    TEXT NOT NULL,
    entity_id       UUID REFERENCES dim_entities(id),
    debit_amount    NUMERIC(18,2) NOT NULL DEFAULT 0,
    credit_amount   NUMERIC(18,2) NOT NULL DEFAULT 0,
    description     TEXT,
    reference       TEXT,
    source          TEXT,                  -- 'erp','manual','import'
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE fact_invoices (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    invoice_number  TEXT NOT NULL,
    invoice_date    DATE NOT NULL,
    due_date        DATE NOT NULL,
    customer_id     UUID REFERENCES dim_customers(id),
    entity_id       UUID REFERENCES dim_entities(id),
    subtotal        NUMERIC(18,2) NOT NULL,
    tax_amount      NUMERIC(18,2) NOT NULL DEFAULT 0,
    total_amount    NUMERIC(18,2) NOT NULL,
    paid_amount     NUMERIC(18,2) NOT NULL DEFAULT 0,
    status          TEXT NOT NULL CHECK (status IN ('draft','sent','partial','paid','overdue','void')),
    currency        CHAR(3) NOT NULL DEFAULT 'USD',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, invoice_number)
);

CREATE TABLE fact_bills (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    bill_number     TEXT NOT NULL,
    bill_date       DATE NOT NULL,
    due_date        DATE NOT NULL,
    vendor_id       UUID REFERENCES dim_vendors(id),
    entity_id       UUID REFERENCES dim_entities(id),
    subtotal        NUMERIC(18,2) NOT NULL,
    tax_amount      NUMERIC(18,2) NOT NULL DEFAULT 0,
    total_amount    NUMERIC(18,2) NOT NULL,
    paid_amount     NUMERIC(18,2) NOT NULL DEFAULT 0,
    status          TEXT NOT NULL CHECK (status IN ('received','approved','partial','paid','void')),
    category        TEXT,
    currency        CHAR(3) NOT NULL DEFAULT 'USD',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, bill_number)
);

CREATE TABLE fact_payments (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    payment_date    DATE NOT NULL,
    payment_type    TEXT NOT NULL CHECK (payment_type IN ('received','made')),
    reference_id    UUID,                  -- invoice_id or bill_id
    reference_type  TEXT,                  -- 'invoice' or 'bill'
    amount          NUMERIC(18,2) NOT NULL,
    method          TEXT,                  -- 'bank_transfer','check','card'
    account_code    TEXT,
    currency        CHAR(3) NOT NULL DEFAULT 'USD',
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE fact_payroll (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    period          TEXT NOT NULL,         -- e.g. '2024-01'
    entity_id       UUID REFERENCES dim_entities(id),
    employee_count  INT NOT NULL,
    gross_salaries  NUMERIC(18,2) NOT NULL,
    taxes           NUMERIC(18,2) NOT NULL DEFAULT 0,
    benefits        NUMERIC(18,2) NOT NULL DEFAULT 0,
    net_payroll     NUMERIC(18,2) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, period, entity_id)
);

CREATE TABLE fact_bank_txns (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    txn_date        DATE NOT NULL,
    account_code    TEXT NOT NULL,
    description     TEXT,
    debit_amount    NUMERIC(18,2) NOT NULL DEFAULT 0,
    credit_amount   NUMERIC(18,2) NOT NULL DEFAULT 0,
    balance         NUMERIC(18,2),
    category        TEXT,
    reference       TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- DOCUMENT STORE (File fallback + RAG)
-- ============================================================================

CREATE TABLE documents (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    file_name       TEXT NOT NULL,
    file_path       TEXT NOT NULL,
    doc_type        TEXT NOT NULL CHECK (doc_type IN ('invoice','contract','report','policy','statement','notes','other')),
    period          TEXT,                  -- e.g. '2024-01'
    entity_name     TEXT,
    uploaded_at     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    processed_at    TIMESTAMPTZ,
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','processing','indexed','error'))
);

CREATE TABLE document_chunks (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    document_id     UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index     INT NOT NULL,
    chunk_text      TEXT NOT NULL,
    embedding       vector(1536),          -- Claude/OpenAI embedding dim
    metadata        JSONB NOT NULL DEFAULT '{}'::JSONB,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Vector similarity search index
CREATE INDEX idx_document_chunks_embedding
    ON document_chunks USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 100);

-- ============================================================================
-- CHAT HISTORY (multi-turn, per-tenant)
-- ============================================================================

CREATE TABLE chat_sessions (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    user_id         TEXT NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_active     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE chat_messages (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    session_id      UUID NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    role            TEXT NOT NULL CHECK (role IN ('user','assistant')),
    content         TEXT NOT NULL,
    sources         JSONB,                 -- cited sources
    data_mode       TEXT CHECK (data_mode IN ('db','files','hybrid')),
    latency_ms      INT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- ANOMALY ALERTS
-- ============================================================================

CREATE TABLE anomaly_alerts (
    id              UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id),
    alert_type      TEXT NOT NULL,         -- 'spend_spike','ar_aging','payroll_drift','inventory_aging'
    severity        TEXT NOT NULL CHECK (severity IN ('info','warning','critical')),
    title           TEXT NOT NULL,
    detail          TEXT NOT NULL,
    metric_value    NUMERIC(18,2),
    baseline_value  NUMERIC(18,2),
    delta_pct       NUMERIC(8,2),
    period          TEXT,
    is_resolved     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ============================================================================
-- INDEXES FOR PERFORMANCE
-- ============================================================================

CREATE INDEX idx_gl_tenant_period     ON fact_gl_entries (tenant_id, period);
CREATE INDEX idx_gl_tenant_date       ON fact_gl_entries (tenant_id, entry_date);
CREATE INDEX idx_gl_account           ON fact_gl_entries (tenant_id, account_code);
CREATE INDEX idx_invoices_tenant      ON fact_invoices (tenant_id, invoice_date);
CREATE INDEX idx_invoices_customer    ON fact_invoices (tenant_id, customer_id);
CREATE INDEX idx_invoices_status      ON fact_invoices (tenant_id, status);
CREATE INDEX idx_bills_tenant         ON fact_bills (tenant_id, bill_date);
CREATE INDEX idx_bills_vendor         ON fact_bills (tenant_id, vendor_id);
CREATE INDEX idx_bank_tenant_date     ON fact_bank_txns (tenant_id, txn_date);
CREATE INDEX idx_docs_tenant          ON documents (tenant_id, status);
CREATE INDEX idx_chunks_tenant_doc    ON document_chunks (tenant_id, document_id);
CREATE INDEX idx_alerts_tenant        ON anomaly_alerts (tenant_id, is_resolved, created_at);
