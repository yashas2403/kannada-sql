-- =============================================================================
-- Migration 002: Mutual Funds Database Schema
-- Replaces dvdrental.  Modelled after KFintech / CAMS data structures.
-- Tenant-scoped: every table carrying fund/investor data has tenant_id.
-- =============================================================================


-- ---------------------------------------------------------------------------
-- FUND HOUSES  (AMCs — Asset Management Companies)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS fund_houses (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    amc_code        TEXT NOT NULL,                  -- e.g. "HDFC", "ICICI", "SBI"
    amc_name        TEXT NOT NULL,
    sebi_reg_no     TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, amc_code)
);

CREATE INDEX IF NOT EXISTS idx_fh_tenant ON fund_houses(tenant_id);


-- ---------------------------------------------------------------------------
-- MUTUAL FUND SCHEMES
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS schemes (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    fund_house_id   UUID NOT NULL REFERENCES fund_houses(id) ON DELETE CASCADE,
    isin            TEXT NOT NULL UNIQUE,           -- e.g. INF204K01V62
    amfi_code       TEXT,                           -- AMFI scheme code
    scheme_name     TEXT NOT NULL,
    scheme_type     TEXT NOT NULL,                  -- 'Equity','Debt','Hybrid','Index','ELSS'
    scheme_category TEXT,                           -- 'Large Cap','Mid Cap','Flexi Cap', etc.
    plan_type       TEXT NOT NULL DEFAULT 'Regular', -- 'Regular','Direct'
    option_type     TEXT NOT NULL DEFAULT 'Growth',  -- 'Growth','IDCW'
    benchmark       TEXT,
    fund_manager    TEXT,
    launch_date     DATE,
    closure_date    DATE,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_schemes_tenant   ON schemes(tenant_id);
CREATE INDEX IF NOT EXISTS idx_schemes_isin     ON schemes(isin);
CREATE INDEX IF NOT EXISTS idx_schemes_amfi     ON schemes(amfi_code);
CREATE INDEX IF NOT EXISTS idx_schemes_type     ON schemes(scheme_type, scheme_category);

CREATE TRIGGER trg_schemes_updated_at
BEFORE UPDATE ON schemes
FOR EACH ROW EXECUTE FUNCTION set_updated_at();


-- ---------------------------------------------------------------------------
-- DAILY NAV  (Net Asset Value)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS nav_history (
    id              BIGSERIAL PRIMARY KEY,
    scheme_id       UUID NOT NULL REFERENCES schemes(id) ON DELETE CASCADE,
    nav_date        DATE NOT NULL,
    nav             NUMERIC(18,4) NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (scheme_id, nav_date)
);

CREATE INDEX IF NOT EXISTS idx_nav_scheme_date ON nav_history(scheme_id, nav_date DESC);


-- ---------------------------------------------------------------------------
-- INVESTORS  (KYC-verified individuals / entities)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS investors (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    pan             CITEXT NOT NULL,                -- Permanent Account Number (unique per person)
    folio_prefix    TEXT,                           -- AMC-assigned folio prefix
    full_name       TEXT NOT NULL,
    email           CITEXT,
    mobile          TEXT,
    kyc_status      TEXT NOT NULL DEFAULT 'pending',-- 'pending','verified','rejected'
    kyc_date        DATE,
    dob             DATE,
    address_line1   TEXT,
    address_line2   TEXT,
    city            TEXT,
    state           TEXT,
    pincode         TEXT,
    country         TEXT NOT NULL DEFAULT 'India',
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, pan)
);

CREATE INDEX IF NOT EXISTS idx_inv_tenant ON investors(tenant_id);
CREATE INDEX IF NOT EXISTS idx_inv_pan    ON investors(pan);
CREATE INDEX IF NOT EXISTS idx_inv_email  ON investors(email);

CREATE TRIGGER trg_investors_updated_at
BEFORE UPDATE ON investors
FOR EACH ROW EXECUTE FUNCTION set_updated_at();


-- ---------------------------------------------------------------------------
-- FOLIOS  (investor ↔ AMC account)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS folios (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    investor_id     UUID NOT NULL REFERENCES investors(id) ON DELETE CASCADE,
    fund_house_id   UUID NOT NULL REFERENCES fund_houses(id) ON DELETE CASCADE,
    folio_number    TEXT NOT NULL,
    joint_holder1   TEXT,
    joint_holder2   TEXT,
    mode_of_holding TEXT NOT NULL DEFAULT 'Single',  -- 'Single','Joint','Anyone or Survivor'
    nominee_name    TEXT,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, folio_number)
);

CREATE INDEX IF NOT EXISTS idx_folios_investor ON folios(investor_id);
CREATE INDEX IF NOT EXISTS idx_folios_tenant   ON folios(tenant_id);


-- ---------------------------------------------------------------------------
-- TRANSACTIONS  (the core ledger)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS transactions (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    folio_id        UUID NOT NULL REFERENCES folios(id) ON DELETE CASCADE,
    scheme_id       UUID NOT NULL REFERENCES schemes(id) ON DELETE CASCADE,
    transaction_type TEXT NOT NULL,                 -- 'Purchase','Redemption','Switch_In','Switch_Out','SIP','SWP','Dividend'
    transaction_date DATE NOT NULL,
    amount          NUMERIC(18,2),                  -- NULL for unit-based txns
    units           NUMERIC(18,4),
    nav             NUMERIC(18,4) NOT NULL,
    stamp_duty      NUMERIC(18,4) NOT NULL DEFAULT 0,
    exit_load       NUMERIC(18,4) NOT NULL DEFAULT 0,
    net_amount      NUMERIC(18,2),
    settlement_date DATE,
    reference_no    TEXT,                           -- RTA/AMC reference
    remarks         TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_txn_tenant      ON transactions(tenant_id);
CREATE INDEX IF NOT EXISTS idx_txn_folio       ON transactions(folio_id);
CREATE INDEX IF NOT EXISTS idx_txn_scheme      ON transactions(scheme_id);
CREATE INDEX IF NOT EXISTS idx_txn_date        ON transactions(transaction_date DESC);
CREATE INDEX IF NOT EXISTS idx_txn_type        ON transactions(transaction_type);


-- ---------------------------------------------------------------------------
-- PORTFOLIO HOLDINGS  (materialized snapshot — recomputed daily)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS holdings (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    folio_id        UUID NOT NULL REFERENCES folios(id) ON DELETE CASCADE,
    scheme_id       UUID NOT NULL REFERENCES schemes(id) ON DELETE CASCADE,
    units_held      NUMERIC(18,4) NOT NULL DEFAULT 0,
    avg_cost_nav    NUMERIC(18,4),                  -- weighted average cost
    invested_value  NUMERIC(18,2),                  -- total cost basis
    current_value   NUMERIC(18,2),                  -- units × latest NAV
    unrealised_pnl  NUMERIC(18,2),                  -- current_value - invested_value
    xirr            NUMERIC(8,4),                   -- annualised return %
    as_of_date      DATE NOT NULL,
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (folio_id, scheme_id, as_of_date)
);

CREATE INDEX IF NOT EXISTS idx_holdings_tenant   ON holdings(tenant_id);
CREATE INDEX IF NOT EXISTS idx_holdings_folio    ON holdings(folio_id);
CREATE INDEX IF NOT EXISTS idx_holdings_scheme   ON holdings(scheme_id);
CREATE INDEX IF NOT EXISTS idx_holdings_date     ON holdings(as_of_date DESC);


-- ---------------------------------------------------------------------------
-- SIP / STP / SWP  MANDATES
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS mandates (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    folio_id        UUID NOT NULL REFERENCES folios(id) ON DELETE CASCADE,
    scheme_id       UUID NOT NULL REFERENCES schemes(id) ON DELETE CASCADE,
    mandate_type    TEXT NOT NULL,                  -- 'SIP','STP','SWP'
    frequency       TEXT NOT NULL DEFAULT 'Monthly',-- 'Daily','Weekly','Monthly','Quarterly'
    amount          NUMERIC(18,2),
    start_date      DATE NOT NULL,
    end_date        DATE,
    next_due_date   DATE,
    installments_total INT,
    installments_done  INT NOT NULL DEFAULT 0,
    status          TEXT NOT NULL DEFAULT 'Active', -- 'Active','Paused','Completed','Cancelled'
    bank_mandate_id TEXT,                           -- NACH/UPI mandate ref
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mandates_tenant   ON mandates(tenant_id);
CREATE INDEX IF NOT EXISTS idx_mandates_folio    ON mandates(folio_id);
CREATE INDEX IF NOT EXISTS idx_mandates_due      ON mandates(next_due_date) WHERE status='Active';

CREATE TRIGGER trg_mandates_updated_at
BEFORE UPDATE ON mandates
FOR EACH ROW EXECUTE FUNCTION set_updated_at();


-- ---------------------------------------------------------------------------
-- USEFUL VIEWS
-- ---------------------------------------------------------------------------

-- Investor portfolio summary (current holdings across all schemes)
CREATE OR REPLACE VIEW v_investor_portfolio AS
SELECT
    i.tenant_id,
    i.id          AS investor_id,
    i.full_name,
    i.pan,
    s.scheme_name,
    s.scheme_type,
    fh.amc_name,
    h.units_held,
    h.invested_value,
    h.current_value,
    h.unrealised_pnl,
    CASE
        WHEN h.invested_value > 0
        THEN ROUND((h.unrealised_pnl / h.invested_value) * 100, 2)
        ELSE NULL
    END           AS return_pct,
    h.as_of_date
FROM holdings h
JOIN folios   f  ON f.id = h.folio_id
JOIN investors i ON i.id = f.investor_id
JOIN schemes  s  ON s.id = h.scheme_id
JOIN fund_houses fh ON fh.id = s.fund_house_id
WHERE h.as_of_date = (
    SELECT MAX(as_of_date) FROM holdings WHERE folio_id = h.folio_id AND scheme_id = h.scheme_id
);


-- AUM by scheme (latest NAV × total units)
CREATE OR REPLACE VIEW v_scheme_aum AS
SELECT
    s.tenant_id,
    s.id          AS scheme_id,
    s.isin,
    s.scheme_name,
    s.scheme_type,
    fh.amc_name,
    SUM(h.units_held)       AS total_units,
    SUM(h.current_value)    AS aum,
    COUNT(DISTINCT f.investor_id) AS investor_count
FROM holdings h
JOIN schemes s  ON s.id = h.scheme_id
JOIN fund_houses fh ON fh.id = s.fund_house_id
JOIN folios  f  ON f.id = h.folio_id
WHERE h.as_of_date = (SELECT MAX(as_of_date) FROM holdings WHERE scheme_id = h.scheme_id)
GROUP BY s.tenant_id, s.id, s.isin, s.scheme_name, s.scheme_type, fh.amc_name;
