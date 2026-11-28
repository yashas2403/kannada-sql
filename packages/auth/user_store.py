"""
PostgreSQL-backed UserStore with multi-tenant support.
Replaces the old SQLite user_store.py entirely.

Responsibilities:
 - User CRUD within a tenant
 - bcrypt password hashing (via werkzeug)
 - Account lockout (5 failed attempts → 15-min freeze)
 - Refresh-token lifecycle
 - Audit-log writes
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import psycopg2
import psycopg2.extras
from werkzeug.security import check_password_hash, generate_password_hash

# Register UUID adapter so psycopg2 returns uuid.UUID objects
psycopg2.extras.register_uuid()

_LOCKOUT_ATTEMPTS = 5
_LOCKOUT_MINUTES  = 15
_RT_EXPIRY_DAYS   = 30


class UserStore:
    """
    Thread-safe (new connection per call) user store backed by PostgreSQL.
    Pass a DSN string or keyword-argument dict accepted by psycopg2.connect().
    """

    def __init__(self, dsn: str | None = None, **conn_kwargs):
        self._dsn = dsn
        self._conn_kwargs = conn_kwargs

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _connect(self):
        if self._dsn:
            conn = psycopg2.connect(self._dsn, cursor_factory=psycopg2.extras.RealDictCursor)
        else:
            conn = psycopg2.connect(cursor_factory=psycopg2.extras.RealDictCursor, **self._conn_kwargs)
        conn.autocommit = False
        return conn

    def _exec(self, sql: str, params=None, *, fetch: str = "none"):
        """Execute SQL and optionally return rows."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params or ())
                conn.commit()
                if fetch == "one":
                    return cur.fetchone()
                if fetch == "all":
                    return cur.fetchall()
                return None

    # ------------------------------------------------------------------
    # Tenant helpers
    # ------------------------------------------------------------------

    def get_or_create_tenant(self, slug: str, display_name: str) -> Dict:
        row = self._exec(
            "SELECT * FROM tenants WHERE slug = %s",
            (slug,), fetch="one"
        )
        if row:
            return dict(row)
        row = self._exec(
            """INSERT INTO tenants (slug, display_name)
               VALUES (%s, %s)
               RETURNING *""",
            (slug, display_name), fetch="one"
        )
        return dict(row)

    def get_platform_tenant_id(self) -> uuid.UUID:
        row = self._exec(
            "SELECT id FROM tenants WHERE slug = '_platform'",
            fetch="one"
        )
        if not row:
            raise RuntimeError("Platform tenant missing — run migration 001 first.")
        return row["id"]

    # ------------------------------------------------------------------
    # User management
    # ------------------------------------------------------------------

    def count_users(self, tenant_id: uuid.UUID | None = None) -> int:
        if tenant_id:
            row = self._exec(
                "SELECT COUNT(*) AS c FROM users WHERE tenant_id = %s",
                (str(tenant_id),), fetch="one"
            )
        else:
            row = self._exec("SELECT COUNT(*) AS c FROM users", fetch="one")
        return int(row["c"]) if row else 0

    def create_user(
        self,
        tenant_id: uuid.UUID,
        username: str,
        password: str,
        role_name: str = "viewer",
        email: str | None = None,
        must_change_pw: bool = False,
        granted_by: uuid.UUID | None = None,
    ) -> Dict:
        pw_hash = generate_password_hash(password)
        with self._connect() as conn:
            with conn.cursor() as cur:
                # Insert user
                cur.execute(
                    """INSERT INTO users
                           (tenant_id, username, email, password_hash, must_change_pw)
                       VALUES (%s, %s, %s, %s, %s)
                       RETURNING *""",
                    (str(tenant_id), username.strip().lower(), email, pw_hash, must_change_pw)
                )
                user = dict(cur.fetchone())

                # Resolve role (tenant-scoped first, fallback to system role)
                cur.execute(
                    """SELECT id FROM roles
                       WHERE name = %s
                         AND (tenant_id = %s OR tenant_id IS NULL)
                       ORDER BY tenant_id NULLS LAST
                       LIMIT 1""",
                    (role_name, str(tenant_id))
                )
                role_row = cur.fetchone()
                if role_row:
                    cur.execute(
                        """INSERT INTO user_roles (user_id, role_id, granted_by)
                           VALUES (%s, %s, %s)
                           ON CONFLICT DO NOTHING""",
                        (str(user["id"]), role_row["id"],
                         str(granted_by) if granted_by else None)
                    )

                conn.commit()

        user.pop("password_hash", None)
        return user

    def get_by_id(self, user_id: uuid.UUID) -> Optional[Dict]:
        row = self._exec(
            """SELECT u.id, u.tenant_id, u.username, u.email, u.is_active,
                      u.last_login_at, u.must_change_pw,
                      ARRAY_AGG(r.name) FILTER (WHERE r.name IS NOT NULL) AS roles
               FROM users u
               LEFT JOIN user_roles ur ON ur.user_id = u.id
               LEFT JOIN roles r       ON r.id = ur.role_id
               WHERE u.id = %s
               GROUP BY u.id""",
            (str(user_id),), fetch="one"
        )
        return dict(row) if row else None

    def get_by_username(self, tenant_id: uuid.UUID, username: str) -> Optional[Dict]:
        row = self._exec(
            """SELECT u.*, ARRAY_AGG(r.name) FILTER (WHERE r.name IS NOT NULL) AS roles
               FROM users u
               LEFT JOIN user_roles ur ON ur.user_id = u.id
               LEFT JOIN roles r       ON r.id = ur.role_id
               WHERE u.tenant_id = %s AND u.username = %s
               GROUP BY u.id""",
            (str(tenant_id), username.strip().lower()), fetch="one"
        )
        return dict(row) if row else None

    def list_users(self, tenant_id: uuid.UUID) -> List[Dict]:
        rows = self._exec(
            """SELECT u.id, u.username, u.email, u.is_active, u.created_at,
                      ARRAY_AGG(r.name) FILTER (WHERE r.name IS NOT NULL) AS roles
               FROM users u
               LEFT JOIN user_roles ur ON ur.user_id = u.id
               LEFT JOIN roles r       ON r.id = ur.role_id
               WHERE u.tenant_id = %s
               GROUP BY u.id
               ORDER BY u.created_at""",
            (str(tenant_id),), fetch="all"
        )
        return [dict(r) for r in rows] if rows else []

    def update_user(self, user_id: uuid.UUID, **fields) -> Optional[Dict]:
        allowed = {"email", "is_active", "must_change_pw"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return self.get_by_id(user_id)
        set_clause = ", ".join(f"{k} = %s" for k in updates)
        vals = list(updates.values()) + [str(user_id)]
        self._exec(
            f"UPDATE users SET {set_clause} WHERE id = %s",
            vals
        )
        return self.get_by_id(user_id)

    def change_password(self, user_id: uuid.UUID, new_password: str) -> None:
        pw_hash = generate_password_hash(new_password)
        self._exec(
            "UPDATE users SET password_hash=%s, must_change_pw=FALSE WHERE id=%s",
            (pw_hash, str(user_id))
        )

    def assign_role(
        self,
        user_id: uuid.UUID,
        role_name: str,
        tenant_id: uuid.UUID,
        granted_by: uuid.UUID | None = None,
    ) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """SELECT id FROM roles
                       WHERE name=%s AND (tenant_id=%s OR tenant_id IS NULL)
                       ORDER BY tenant_id NULLS LAST LIMIT 1""",
                    (role_name, str(tenant_id))
                )
                role = cur.fetchone()
                if not role:
                    raise ValueError(f"Role '{role_name}' not found")
                cur.execute(
                    """INSERT INTO user_roles (user_id, role_id, granted_by)
                       VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""",
                    (str(user_id), role["id"], str(granted_by) if granted_by else None)
                )
                conn.commit()

    def revoke_role(self, user_id: uuid.UUID, role_name: str, tenant_id: uuid.UUID) -> None:
        self._exec(
            """DELETE FROM user_roles
               WHERE user_id=%s
                 AND role_id=(
                     SELECT id FROM roles
                     WHERE name=%s AND (tenant_id=%s OR tenant_id IS NULL)
                     ORDER BY tenant_id NULLS LAST LIMIT 1)""",
            (str(user_id), role_name, str(tenant_id))
        )

    # ------------------------------------------------------------------
    # Login & account lockout
    # ------------------------------------------------------------------

    def verify_login(
        self,
        tenant_id: uuid.UUID,
        username: str,
        password: str,
    ) -> Optional[Dict]:
        """Return sanitised user dict on success, None on failure.
        Side-effects: updates failed_attempts / locked_until, last_login_at."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT * FROM users WHERE tenant_id=%s AND username=%s",
                    (str(tenant_id), username.strip().lower())
                )
                user = cur.fetchone()
                if not user:
                    return None
                user = dict(user)

                # Lockout check
                if user["locked_until"] and user["locked_until"] > datetime.now(timezone.utc):
                    return None  # Still locked

                if not check_password_hash(user["password_hash"], password):
                    new_attempts = user["failed_attempts"] + 1
                    lock_until = None
                    if new_attempts >= _LOCKOUT_ATTEMPTS:
                        lock_until = datetime.now(timezone.utc) + timedelta(minutes=_LOCKOUT_MINUTES)
                    cur.execute(
                        "UPDATE users SET failed_attempts=%s, locked_until=%s WHERE id=%s",
                        (new_attempts, lock_until, str(user["id"]))
                    )
                    conn.commit()
                    return None

                # Successful login — reset counters
                cur.execute(
                    """UPDATE users
                       SET failed_attempts=0, locked_until=NULL, last_login_at=NOW()
                       WHERE id=%s""",
                    (str(user["id"]),)
                )
                conn.commit()

        # Fetch enriched user (with roles)
        return self.get_by_id(user["id"])

    # ------------------------------------------------------------------
    # Permissions  (flattened set for fast in-process checks)
    # ------------------------------------------------------------------

    def get_permissions(self, user_id: uuid.UUID) -> set[str]:
        rows = self._exec(
            """SELECT DISTINCT p.code
               FROM user_roles ur
               JOIN role_permissions rp ON rp.role_id  = ur.role_id
               JOIN permissions p       ON p.id        = rp.permission_id
               WHERE ur.user_id = %s""",
            (str(user_id),), fetch="all"
        )
        return {r["code"] for r in rows} if rows else set()

    # ------------------------------------------------------------------
    # Refresh tokens
    # ------------------------------------------------------------------

    def create_refresh_token(
        self,
        user_id: uuid.UUID,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> str:
        raw   = secrets.token_urlsafe(48)
        h     = hashlib.sha256(raw.encode()).hexdigest()
        expiry = datetime.now(timezone.utc) + timedelta(days=_RT_EXPIRY_DAYS)
        self._exec(
            """INSERT INTO refresh_tokens
                   (user_id, token_hash, expires_at, ip_address, user_agent)
               VALUES (%s, %s, %s, %s, %s)""",
            (str(user_id), h, expiry, ip_address, user_agent)
        )
        return raw

    def rotate_refresh_token(
        self,
        raw_token: str,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> Optional[Dict]:
        """Validate token, revoke it, issue a new one. Returns {user_id, new_token}."""
        h = hashlib.sha256(raw_token.encode()).hexdigest()
        row = self._exec(
            """SELECT * FROM refresh_tokens
               WHERE token_hash=%s AND revoked_at IS NULL AND expires_at > NOW()""",
            (h,), fetch="one"
        )
        if not row:
            return None
        # Revoke old
        self._exec(
            "UPDATE refresh_tokens SET revoked_at=NOW() WHERE id=%s",
            (str(row["id"]),)
        )
        new_raw = self.create_refresh_token(row["user_id"], ip_address, user_agent)
        return {"user_id": row["user_id"], "new_token": new_raw}

    def revoke_all_refresh_tokens(self, user_id: uuid.UUID) -> None:
        self._exec(
            "UPDATE refresh_tokens SET revoked_at=NOW() WHERE user_id=%s AND revoked_at IS NULL",
            (str(user_id),)
        )

    # ------------------------------------------------------------------
    # Audit log
    # ------------------------------------------------------------------

    def audit(
        self,
        action: str,
        *,
        tenant_id: uuid.UUID | None = None,
        user_id: uuid.UUID | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        metadata: dict | None = None,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        import json
        self._exec(
            """INSERT INTO audit_log
                   (tenant_id, user_id, action, resource_type, resource_id,
                    metadata, ip_address, user_agent)
               VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
            (
                str(tenant_id)   if tenant_id   else None,
                str(user_id)     if user_id     else None,
                action,
                resource_type,
                resource_id,
                json.dumps(metadata) if metadata else None,
                ip_address,
                user_agent,
            )
        )
