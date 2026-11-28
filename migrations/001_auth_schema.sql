-- =============================================================================
-- Migration 001: Full Auth + RBAC Schema (PostgreSQL)
-- Replaces SQLite auth.db entirely.
-- Designed for multi-tenant / multi-customer deployment.
-- =============================================================================

-- Enable pgcrypto for UUID generation
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "citext";   -- case-insensitive text (usernames/emails)


-- ---------------------------------------------------------------------------
-- TENANTS  (customers / fund houses)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tenants (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug            TEXT NOT NULL UNIQUE,           -- e.g. "kfintech", "cams"
    display_name    TEXT NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- Super-tenant for platform admins (not a real customer)
INSERT INTO tenants (slug, display_name)
VALUES ('_platform', 'Platform Administration')
ON CONFLICT (slug) DO NOTHING;


-- ---------------------------------------------------------------------------
-- ROLES  (permission groups, can be tenant-scoped)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS roles (
    id              SERIAL PRIMARY KEY,
    name            TEXT NOT NULL,                  -- 'superadmin','admin','analyst','viewer'
    tenant_id       UUID REFERENCES tenants(id) ON DELETE CASCADE,
    description     TEXT,
    is_system       BOOLEAN NOT NULL DEFAULT FALSE, -- system roles cannot be deleted
    UNIQUE (name, tenant_id)
);

-- Platform-level system roles (tenant_id = NULL means platform-wide)
INSERT INTO roles (name, tenant_id, description, is_system) VALUES
    ('superadmin',  NULL, 'Full platform control',                 TRUE),
    ('admin',       NULL, 'Tenant-level admin',                    TRUE),
    ('analyst',     NULL, 'Can run NL queries and view schemas',   TRUE),
    ('viewer',      NULL, 'Read-only dashboard access',            TRUE)
ON CONFLICT (name, tenant_id) DO NOTHING;


-- ---------------------------------------------------------------------------
-- PERMISSIONS  (fine-grained capabilities)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS permissions (
    id              SERIAL PRIMARY KEY,
    code            TEXT NOT NULL UNIQUE,           -- e.g. 'query:run', 'schema:view'
    description     TEXT,
    category        TEXT                            -- 'query', 'schema', 'user', 'tenant'
);

INSERT INTO permissions (code, description, category) VALUES
    -- Query permissions
    ('query:run',           'Execute NL→SQL queries',            'query'),
    ('query:history',       'View own query history',            'query'),
    ('query:history:all',   'View all users'' query history',    'query'),
    ('query:export',        'Export query results',              'query'),
    -- Schema permissions
    ('schema:view',         'Browse database schema',            'schema'),
    ('schema:describe',     'Get AI schema descriptions',        'schema'),
    -- User management
    ('user:create',         'Create users within own tenant',    'user'),
    ('user:read',           'List users within own tenant',      'user'),
    ('user:update',         'Modify users within own tenant',    'user'),
    ('user:delete',         'Delete users within own tenant',    'user'),
    ('user:assign_role',    'Assign roles to users',             'user'),
    -- Tenant management (superadmin only)
    ('tenant:create',       'Create new tenants',                'tenant'),
    ('tenant:read',         'List all tenants',                  'tenant'),
    ('tenant:update',       'Modify tenant settings',            'tenant'),
    ('tenant:delete',       'Deactivate tenants',                'tenant'),
    -- Data source management
    ('datasource:manage',   'Add/modify DB connections',         'datasource')
ON CONFLICT (code) DO NOTHING;


-- ---------------------------------------------------------------------------
-- ROLE → PERMISSION  mapping
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS role_permissions (
    role_id         INT  NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    permission_id   INT  NOT NULL REFERENCES permissions(id) ON DELETE CASCADE,
    PRIMARY KEY (role_id, permission_id)
);

-- Helper: bulk-assign permissions to a named system role
DO $$
DECLARE
    r_superadmin    INT;
    r_admin         INT;
    r_analyst       INT;
    r_viewer        INT;
BEGIN
    SELECT id INTO r_superadmin FROM roles WHERE name='superadmin' AND tenant_id IS NULL;
    SELECT id INTO r_admin      FROM roles WHERE name='admin'      AND tenant_id IS NULL;
    SELECT id INTO r_analyst    FROM roles WHERE name='analyst'    AND tenant_id IS NULL;
    SELECT id INTO r_viewer     FROM roles WHERE name='viewer'     AND tenant_id IS NULL;

    -- superadmin gets everything
    INSERT INTO role_permissions (role_id, permission_id)
        SELECT r_superadmin, id FROM permissions
        ON CONFLICT DO NOTHING;

    -- admin: everything except tenant:delete and cross-tenant history
    INSERT INTO role_permissions (role_id, permission_id)
        SELECT r_admin, id FROM permissions
        WHERE code NOT IN ('tenant:create','tenant:delete','query:history:all')
        ON CONFLICT DO NOTHING;

    -- analyst: query + schema
    INSERT INTO role_permissions (role_id, permission_id)
        SELECT r_analyst, id FROM permissions
        WHERE category IN ('query','schema')
        ON CONFLICT DO NOTHING;

    -- viewer: schema view + own history only
    INSERT INTO role_permissions (role_id, permission_id)
        SELECT r_viewer, id FROM permissions
        WHERE code IN ('schema:view','query:history')
        ON CONFLICT DO NOTHING;
END $$;


-- ---------------------------------------------------------------------------
-- USERS
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id       UUID NOT NULL REFERENCES tenants(id) ON DELETE CASCADE,
    username        CITEXT NOT NULL,
    email           CITEXT,
    password_hash   TEXT NOT NULL,
    is_active       BOOLEAN NOT NULL DEFAULT TRUE,
    must_change_pw  BOOLEAN NOT NULL DEFAULT FALSE,
    last_login_at   TIMESTAMPTZ,
    failed_attempts INT NOT NULL DEFAULT 0,
    locked_until    TIMESTAMPTZ,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (tenant_id, username)
);

CREATE INDEX IF NOT EXISTS idx_users_tenant   ON users(tenant_id);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);


-- ---------------------------------------------------------------------------
-- USER → ROLE  (a user can have multiple roles within their tenant)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS user_roles (
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role_id         INT  NOT NULL REFERENCES roles(id) ON DELETE CASCADE,
    granted_by      UUID REFERENCES users(id) ON DELETE SET NULL,
    granted_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (user_id, role_id)
);


-- ---------------------------------------------------------------------------
-- REFRESH TOKENS  (for stateless JWT refresh flow)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS refresh_tokens (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_hash      TEXT NOT NULL UNIQUE,           -- SHA-256 of the raw token
    issued_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    expires_at      TIMESTAMPTZ NOT NULL,
    revoked_at      TIMESTAMPTZ,
    user_agent      TEXT,
    ip_address      INET
);

CREATE INDEX IF NOT EXISTS idx_rt_user ON refresh_tokens(user_id);


-- ---------------------------------------------------------------------------
-- AUDIT LOG  (immutable; append-only)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS audit_log (
    id              BIGSERIAL PRIMARY KEY,
    tenant_id       UUID REFERENCES tenants(id) ON DELETE SET NULL,
    user_id         UUID REFERENCES users(id) ON DELETE SET NULL,
    action          TEXT NOT NULL,                  -- 'login','logout','query:run', etc.
    resource_type   TEXT,
    resource_id     TEXT,
    metadata        JSONB,
    ip_address      INET,
    user_agent      TEXT,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_tenant    ON audit_log(tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_user      ON audit_log(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_action    ON audit_log(action);


-- ---------------------------------------------------------------------------
-- updated_at auto-trigger
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER LANGUAGE plpgsql AS $$
BEGIN NEW.updated_at = NOW(); RETURN NEW; END $$;

DO $$
DECLARE tbl TEXT;
BEGIN
    FOREACH tbl IN ARRAY ARRAY['tenants','users'] LOOP
        EXECUTE format(
            'DROP TRIGGER IF EXISTS trg_updated_at ON %I;
             CREATE TRIGGER trg_updated_at
             BEFORE UPDATE ON %I
             FOR EACH ROW EXECUTE FUNCTION set_updated_at();', tbl, tbl);
    END LOOP;
END $$;
