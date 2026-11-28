"""
Role-Based Access Control helpers for Flask-JWT-Extended.

Two levels of enforcement:
  1. @roles_required('admin', 'analyst')  — coarse role check (unchanged API)
  2. @permission_required('query:run')    — fine-grained permission check
     (looks up the user's permission set from the DB via UserStore)

Both decorators short-circuit with 403 on failure and always validate the JWT first.
"""

from __future__ import annotations

from functools import wraps
from typing import Callable

from flask import current_app, jsonify, request
from flask_jwt_extended import get_jwt, get_jwt_identity, verify_jwt_in_request


# ---------------------------------------------------------------------------
# Coarse role check (no DB round-trip — role is in the JWT claim)
# ---------------------------------------------------------------------------

def roles_required(*allowed_roles: str) -> Callable:
    """Ensure JWT is valid and role claim is in allowed_roles."""
    allowed = set(allowed_roles)

    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            verify_jwt_in_request()
            claims = get_jwt() or {}
            role = claims.get("role", "")
            if role not in allowed:
                return jsonify({"success": False, "error": "Insufficient permissions"}), 403
            return fn(*args, **kwargs)
        return wrapper

    return decorator


# ---------------------------------------------------------------------------
# Fine-grained permission check (hits DB to resolve user→role→permission set)
# ---------------------------------------------------------------------------

def permission_required(*needed_permissions: str) -> Callable:
    """
    Decorator that verifies the authenticated user holds ALL listed permissions.
    Requires 'user_store' to be set on current_app (done in create_app()).
    """
    needed = set(needed_permissions)

    def decorator(fn: Callable) -> Callable:
        @wraps(fn)
        def wrapper(*args, **kwargs):
            verify_jwt_in_request()
            import uuid
            user_id = uuid.UUID(get_jwt_identity())
            store   = current_app.extensions["user_store"]
            perms   = store.get_permissions(user_id)
            missing = needed - perms
            if missing:
                return jsonify({
                    "success": False,
                    "error": "Insufficient permissions",
                    "missing": sorted(missing),
                }), 403
            return fn(*args, **kwargs)
        return wrapper

    return decorator


# ---------------------------------------------------------------------------
# Tenant isolation guard
# ---------------------------------------------------------------------------

def tenant_required(fn: Callable) -> Callable:
    """
    Verifies the JWT tenant_id matches the resource being accessed.
    Attach to any route that takes a <tenant_id> path parameter.
    Superadmins bypass this check.
    """
    @wraps(fn)
    def wrapper(*args, **kwargs):
        verify_jwt_in_request()
        claims   = get_jwt() or {}
        jwt_role = claims.get("role", "")
        if jwt_role == "superadmin":
            return fn(*args, **kwargs)

        jwt_tenant = claims.get("tenant_id")
        path_tenant = kwargs.get("tenant_id") or request.view_args.get("tenant_id")

        if jwt_tenant and path_tenant and str(jwt_tenant) != str(path_tenant):
            return jsonify({"success": False, "error": "Tenant mismatch"}), 403
        return fn(*args, **kwargs)
    return wrapper


# ---------------------------------------------------------------------------
# Utility: check without raising (useful in templates / service layer)
# ---------------------------------------------------------------------------

def role_hierarchy(role: str) -> tuple[str, ...]:
    """Return all roles this role 'inherits' (for coarse checks)."""
    r = (role or "viewer").lower()
    if r == "superadmin":
        return ("superadmin", "admin", "analyst", "viewer")
    if r == "admin":
        return ("admin", "analyst", "viewer")
    if r == "analyst":
        return ("analyst", "viewer")
    return ("viewer",)


def role_allowed(user_role: str, *needed: str) -> bool:
    return bool(set(role_hierarchy(user_role)).intersection(set(needed)))
