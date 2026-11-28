# Architecture & RBAC Design Guide

## What Changed (SQLite → PostgreSQL Auth)

| Aspect | Before | After |
|---|---|---|
| Auth storage | `instance/auth.db` (SQLite) | `mf_platform` PostgreSQL DB |
| User model | id, username, password_hash, role | UUID PK, tenant-scoped, email, lockout fields |
| Roles | Single string column | Separate `roles` table, many-to-many |
| Permissions | None | Fine-grained `permissions` + `role_permissions` tables |
| Tenants | None | `tenants` table — every user/folio/transaction is isolated |
| Refresh tokens | None | `refresh_tokens` table with rotation + revocation |
| Audit trail | None | `audit_log` (append-only, indexed by tenant + user) |

---

## Multi-Tenant Model

```
tenants
  └── users            (one user belongs to one tenant)
       └── user_roles  (a user can have multiple roles)
  └── fund_houses      (each tenant's AMC catalogue)
  └── investors        (each tenant's investor base)
       └── folios
            └── transactions
            └── holdings
            └── mandates
```

**The `_platform` tenant** is special — it's where superadmins live.
Every other tenant is a real customer (e.g. a distributor, an RTA, a fund house).

**Tenant isolation** is enforced at two levels:
1. **Application layer** — `tenant_required` decorator checks JWT `tenant_id` vs path param.
2. **Database layer** — add a Postgres Row-Level Security policy for airtight isolation (see below).

---

## Role Hierarchy

```
superadmin  ← platform admin; bypasses tenant checks; manages tenants
  │
  └── admin       ← tenant admin; manages users within their tenant
        │
        └── analyst    ← runs NL→SQL queries, views schemas
              │
              └── viewer    ← read-only dashboard
```

### Permission Matrix

| Permission | superadmin | admin | analyst | viewer |
|---|:---:|:---:|:---:|:---:|
| `tenant:create` | ✅ | ❌ | ❌ | ❌ |
| `tenant:read` | ✅ | ❌ | ❌ | ❌ |
| `tenant:delete` | ✅ | ❌ | ❌ | ❌ |
| `user:create` | ✅ | ✅ | ❌ | ❌ |
| `user:read` | ✅ | ✅ | ❌ | ❌ |
| `user:update` | ✅ | ✅ | ❌ | ❌ |
| `user:delete` | ✅ | ✅ | ❌ | ❌ |
| `user:assign_role` | ✅ | ✅ | ❌ | ❌ |
| `query:run` | ✅ | ✅ | ✅ | ❌ |
| `query:history` | ✅ | ✅ | ✅ | ✅ |
| `query:history:all` | ✅ | ❌ | ❌ | ❌ |
| `query:export` | ✅ | ✅ | ✅ | ❌ |
| `schema:view` | ✅ | ✅ | ✅ | ✅ |
| `schema:describe` | ✅ | ✅ | ✅ | ❌ |
| `datasource:manage` | ✅ | ✅ | ❌ | ❌ |

---

## JWT Structure

```json
{
  "sub":       "550e8400-e29b-41d4-a716-446655440000",
  "role":      "analyst",
  "roles":     ["analyst"],
  "username":  "john.doe",
  "tenant_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
  "exp":       1749999999
}
```

Access tokens expire in **60 minutes** (configurable).
Refresh tokens live **30 days** and are rotated on every use (old one immediately revoked).

---

## Auth API Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| `POST` | `/api/auth/register` | Public (first user) / Admin JWT | Create user |
| `POST` | `/api/auth/login` | Public | Get access + refresh tokens |
| `POST` | `/api/auth/refresh` | Refresh token in body | Rotate tokens |
| `POST` | `/api/auth/logout` | Access JWT | Revoke all refresh tokens |
| `GET`  | `/api/auth/me` | Access JWT | Own profile + permissions |
| `POST` | `/api/auth/change-password` | Access JWT | Change password |
| `GET`  | `/api/admin/users` | `user:read` permission | List tenant users |
| `POST` | `/api/admin/users/<id>/roles` | `user:assign_role` permission | Assign role |
| `GET`  | `/api/auth/status?tenant_slug=` | Public | First-run detection |

### Login Request
```json
{
  "tenant_slug": "kfintech",
  "username": "alice",
  "password": "secret"
}
```

### Login Response
```json
{
  "success": true,
  "access_token": "eyJ...",
  "refresh_token": "abc123...",
  "user": {
    "id": "...",
    "username": "alice",
    "roles": ["analyst"],
    "tenant_id": "..."
  }
}
```

---

## Postgres Row-Level Security (RLS) — Production Hardening

Add this **after** migrations for airtight DB-level tenant isolation.
Even if app code has a bug, queries physically cannot cross tenant boundaries.

```sql
-- Enable RLS on all tenant-scoped tables
ALTER TABLE investors    ENABLE ROW LEVEL SECURITY;
ALTER TABLE folios       ENABLE ROW LEVEL SECURITY;
ALTER TABLE transactions ENABLE ROW LEVEL SECURITY;
ALTER TABLE holdings     ENABLE ROW LEVEL SECURITY;
ALTER TABLE mandates     ENABLE ROW LEVEL SECURITY;

-- Policy: app user can only see rows for their tenant
-- Pass tenant_id as a session variable: SET app.tenant_id = '...'
CREATE POLICY tenant_isolation ON investors
    USING (tenant_id = current_setting('app.tenant_id')::uuid);

-- Repeat for each table above.

-- In your QueryExecutor, set the variable at connection time:
-- conn.execute("SET app.tenant_id = %s", (tenant_id,))
```

---

## Mutual Funds Schema Overview

```
fund_houses   (AMCs: HDFC, ICICI, SBI, Mirae, etc.)
  └── schemes         (ISIN-keyed, type/category/plan/option)
        └── nav_history   (daily NAV per scheme)

investors     (PAN-keyed, KYC status)
  └── folios          (investor ↔ AMC account)
        └── transactions  (Purchase/Redemption/SIP/Switch/Dividend)
        └── holdings      (daily snapshot: units, cost, current value, XIRR)
        └── mandates      (SIP/STP/SWP with NACH/UPI mandate ref)

Views:
  v_investor_portfolio  — current holdings with return %
  v_scheme_aum          — AUM + investor count per scheme
```

### Example NL Queries This Enables

- *"Show me top 10 schemes by AUM in the equity category"*
- *"List all SIP mandates due this month for tenant kfintech"*
- *"What is the XIRR for investor PAN ABCDE1234F across all folios?"*
- *"Which schemes have had negative NAV movement in the last 30 days?"*

---

## Scaling to Multiple Customers (KFintech, CAMS, etc.)

**Option A — Shared schema (current)**: All tenants in one DB, isolated by `tenant_id` + RLS.
Best for < 50 tenants or when tenants are medium-sized distributors.

**Option B — Schema-per-tenant**: One Postgres schema (`kfintech.investors`, `cams.investors`, etc.) per tenant.
Set `search_path` at connection time. Better isolation, slightly more ops overhead.

**Option C — DB-per-tenant**: Separate Postgres database per customer.
Maximum isolation. Required when customers demand it contractually (large RTAs).
Use a connection router (PgBouncer or a Python `TenantConnectionPool`) to pick the right DB.

### Recommended stack for scaling

```
Load Balancer (nginx)
  └── Flask workers (Gunicorn, 4-8 workers)
        └── PgBouncer (connection pooling)
              └── PostgreSQL primary
                    └── Read replica (for NL queries — route SELECT there)
```

### Connection pool per tenant (Option C sketch)

```python
class TenantConnectionPool:
    _pools: dict[str, pool.ThreadedConnectionPool] = {}

    def get(self, tenant_slug: str):
        if tenant_slug not in self._pools:
            dsn = get_tenant_dsn(tenant_slug)   # lookup from _platform DB
            self._pools[tenant_slug] = pool.ThreadedConnectionPool(2, 10, dsn)
        return self._pools[tenant_slug].getconn()
```

---

## Getting Started

```bash
# 1. Copy env and fill in values
cp .env.example .env

# 2. Create the Postgres DB
createdb mf_platform

# 3. Run migrations (auth schema + mutual funds schema)
python run_migrations.py

# 4. Start the app (bootstrap superadmin is created automatically)
python app.py

# 5. Login
curl -X POST http://localhost:5000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"tenant_slug":"_platform","username":"superadmin","password":"change-me-immediately"}'
```
