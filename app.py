"""
Flask Application — Mutual Funds NL-SQL Platform  v2
Auth fully in PostgreSQL. Multi-tenant aware.
"""

from __future__ import annotations

import sys
import traceback
import uuid
from datetime import timedelta

from flask import Flask, jsonify, render_template, request
from flask_jwt_extended import (
    JWTManager,
    create_access_token,
    get_jwt,
    get_jwt_identity,
    jwt_required,
)

from config import Config
from packages.auth import UserStore
from packages.auth.rbac import permission_required, roles_required, tenant_required


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

def create_app() -> Flask:
    app = Flask(__name__)

    # JWT config
    app.config["SECRET_KEY"]     = Config.SECRET_KEY
    app.config["JWT_SECRET_KEY"] = Config.JWT_SECRET_KEY
    app.config["JWT_ACCESS_TOKEN_EXPIRES"] = timedelta(
        minutes=Config.JWT_ACCESS_TOKEN_EXPIRES_MINUTES
    )

    JWTManager(app)

    # Validate & bootstrap
    try:
        Config.validate()
        Config.create_directories()
    except ValueError as e:
        print(f"❌ Configuration Error: {e}")
        sys.exit(1)

    # Attach UserStore to app so decorators can reach it
    store = UserStore(Config.get_dsn())
    app.extensions["user_store"] = store

    # Bootstrap superadmin
    _bootstrap_admin(store)

    # Register SQL query components
    _register_sql_components(app)

    # Register blueprints / routes
    _register_auth_routes(app, store)
    _register_query_routes(app)

    return app


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

def _bootstrap_admin(store: UserStore) -> None:
    u = Config.ADMIN_BOOTSTRAP_USERNAME.strip()
    p = Config.ADMIN_BOOTSTRAP_PASSWORD
    if not u or not p:
        return
    tenant_slug = (Config.ADMIN_BOOTSTRAP_TENANT or "_platform").strip() or "_platform"
    tenant_name = "Platform Administration" if tenant_slug == "_platform" else tenant_slug.replace("-", " ").title()
    try:
        tenant = store.get_or_create_tenant(tenant_slug, tenant_name)
        tenant_id = tenant["id"]
        if store.count_users(tenant_id) == 0:
            store.create_user(tenant_id, u, p, role_name="superadmin")
            print(f"✅ Bootstrap superadmin '{u}' created in {tenant_slug} tenant.")
    except Exception as exc:
        print(f"⚠️  Bootstrap failed: {exc}")


# ---------------------------------------------------------------------------
# SQL query components
# ---------------------------------------------------------------------------

def _register_sql_components(app: Flask) -> None:
    app.extensions["sql_schema"]   = None
    app.extensions["sql_generator"] = None
    app.extensions["sql_executor"]  = None

    if not Config.is_postgres_configured():
        print("ℹ️  SQL Query Feature: DISABLED (no PostgreSQL config)")
        return

    try:
        from packages.sql_query import QueryExecutor, SchemaAnalyzer, SQLGenerator

        sa = SchemaAnalyzer(
            host=Config.POSTGRES_HOST, port=Config.POSTGRES_PORT,
            database=Config.POSTGRES_DB, user=Config.POSTGRES_USER,
            password=Config.POSTGRES_PASSWORD,
        )
        sg = SQLGenerator(
            model_name=Config.SQL_LLM_MODEL,
            ollama_base_url=Config.OLLAMA_BASE_URL,
        )
        # Verify the local model is reachable before marking feature as enabled
        hc = sg.health_check()
        if not hc.get('ok'):
            raise RuntimeError(
                f"Ollama health-check failed: {hc.get('error')} — {hc.get('hint', '')}"
            )
        qe = QueryExecutor(
            host=Config.POSTGRES_HOST, port=Config.POSTGRES_PORT,
            database=Config.POSTGRES_DB, user=Config.POSTGRES_USER,
            password=Config.POSTGRES_PASSWORD,
            timeout=Config.SQL_QUERY_TIMEOUT, max_rows=Config.SQL_MAX_ROWS,
        )
        sa.connect(); sa.disconnect()

        app.extensions["sql_schema"]    = sa
        app.extensions["sql_generator"] = sg
        app.extensions["sql_executor"]  = qe
        print(f"✅ SQL Query Feature: ENABLED  (db={Config.POSTGRES_DB})")
    except Exception as exc:
        print(f"⚠️  SQL Query Feature: DISABLED — {exc}")


# ---------------------------------------------------------------------------
# Auth routes
# ---------------------------------------------------------------------------

def _register_auth_routes(app: Flask, store: UserStore) -> None:

    # -- Register (admin-only after first user) --
    @app.route("/api/auth/register", methods=["POST"])
    def register():
        data     = request.get_json() or {}
        username = (data.get("username") or "").strip()
        password = data.get("password") or ""
        email    = (data.get("email") or "").strip() or None
        slug     = (data.get("tenant_slug") or Config.ADMIN_BOOTSTRAP_TENANT or "_platform").strip() or "_platform"
        role     = (data.get("role") or "viewer").lower()
        if role == "user":
            role = "viewer"

        if not username or not password:
            return jsonify({"success": False, "error": "username and password required"}), 400

        tenant   = store.get_or_create_tenant(slug, slug.replace("-", " ").title())
        tid      = tenant["id"]
        existing = store.count_users(tid)

        if existing == 0:
            # Very first user in this tenant → superadmin/admin
            role = "superadmin" if slug == "_platform" else "admin"
            granted_by = None
        else:
            # Require valid admin JWT
            from flask_jwt_extended import verify_jwt_in_request
            try:
                verify_jwt_in_request()
            except Exception:
                return jsonify({"success": False, "error": "Admin session required"}), 403
            claims  = get_jwt() or {}
            caller_role = claims.get("role", "")
            if caller_role not in ("superadmin", "admin"):
                return jsonify({"success": False, "error": "Only admins can create users"}), 403
            if role not in ("viewer", "analyst", "admin", "superadmin"):
                role = "viewer"
            granted_by = uuid.UUID(get_jwt_identity())

        try:
            user = store.create_user(
                tid, username, password,
                role_name=role, email=email, granted_by=granted_by
            )
        except Exception as exc:
            msg = str(exc)
            if "unique" in msg.lower():
                return jsonify({"success": False, "error": "Username already exists"}), 409
            return jsonify({"success": False, "error": msg}), 400

        store.audit("user:create", tenant_id=tid, user_id=granted_by,
                    resource_type="user", resource_id=str(user["id"]))
        return jsonify({"success": True, "user_id": str(user["id"]), "role": role}), 201

    # -- Login --
    @app.route("/api/auth/login", methods=["POST"])
    def login():
        data     = request.get_json() or {}
        slug     = (data.get("tenant_slug") or Config.ADMIN_BOOTSTRAP_TENANT or "_platform").strip() or "_platform"
        username = data.get("username", "")
        password = data.get("password", "")

        tenant = store.get_or_create_tenant(slug, slug.replace("-", " ").title())
        tid    = tenant["id"]

        user = store.verify_login(tid, username, password)
        if not user:
            store.audit("login:failed", tenant_id=tid,
                        ip_address=request.remote_addr,
                        metadata={"username": username})
            return jsonify({"success": False, "error": "Invalid credentials"}), 401

        if not user.get("is_active"):
            return jsonify({"success": False, "error": "Account disabled"}), 403

        roles_list = user.get("roles") or []
        primary_role = roles_list[0] if roles_list else "viewer"

        access_token = create_access_token(
            identity=str(user["id"]),
            additional_claims={
                "role":      primary_role,
                "roles":     roles_list,
                "username":  user["username"],
                "tenant_id": str(tid),
            },
        )
        refresh_token = store.create_refresh_token(
            user["id"],
            ip_address=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        user_id = user["id"] if isinstance(user["id"], uuid.UUID) else uuid.UUID(str(user["id"]))
        permissions = sorted(store.get_permissions(user_id))
        store.audit("login:success", tenant_id=tid, user_id=user_id,
                    ip_address=request.remote_addr)

        return jsonify({
            "success":       True,
            "access_token":  access_token,
            "refresh_token": refresh_token,
            "user": {
                "id":          str(user["id"]),
                "username":    user["username"],
                "role":        primary_role,
                "roles":       roles_list,
                "permissions": permissions,
                "tenant_id":   str(tid),
            },
        })

    # -- Token refresh --
    @app.route("/api/auth/refresh", methods=["POST"])
    def refresh():
        data  = request.get_json() or {}
        token = data.get("refresh_token", "")
        result = store.rotate_refresh_token(
            token,
            ip_address=request.remote_addr,
            user_agent=request.headers.get("User-Agent"),
        )
        if not result:
            return jsonify({"success": False, "error": "Invalid or expired refresh token"}), 401

        user = store.get_by_id(result["user_id"])
        roles_list   = user.get("roles") or []
        primary_role = roles_list[0] if roles_list else "viewer"

        access_token = create_access_token(
            identity=str(user["id"]),
            additional_claims={
                "role":      primary_role,
                "roles":     roles_list,
                "username":  user["username"],
                "tenant_id": str(user["tenant_id"]),
            },
        )
        user_id = user["id"] if isinstance(user["id"], uuid.UUID) else uuid.UUID(str(user["id"]))
        permissions = sorted(store.get_permissions(user_id))
        return jsonify({
            "success":       True,
            "access_token":  access_token,
            "refresh_token": result["new_token"],
            "user": {
                "id":          str(user["id"]),
                "username":    user["username"],
                "role":        primary_role,
                "roles":       roles_list,
                "permissions": permissions,
                "tenant_id":   str(user["tenant_id"]),
            },
        })

    # -- Logout (revoke all refresh tokens) --
    @app.route("/api/auth/logout", methods=["POST"])
    @jwt_required()
    def logout():
        uid = uuid.UUID(get_jwt_identity())
        store.revoke_all_refresh_tokens(uid)
        store.audit("logout", user_id=uid, ip_address=request.remote_addr)
        return jsonify({"success": True})

    # -- Current user --
    @app.route("/api/auth/me", methods=["GET"])
    @jwt_required()
    def me():
        uid  = uuid.UUID(get_jwt_identity())
        user = store.get_by_id(uid)
        if not user:
            return jsonify({"success": False, "error": "User not found"}), 404
        roles_list = user.get("roles") or []
        primary_role = roles_list[0] if roles_list else "viewer"
        user["role"] = primary_role
        perms = store.get_permissions(uid)
        return jsonify({"success": True, "user": user, "permissions": sorted(perms)})

    # -- Change password --
    @app.route("/api/auth/change-password", methods=["POST"])
    @jwt_required()
    def change_password():
        uid  = uuid.UUID(get_jwt_identity())
        data = request.get_json() or {}
        new  = data.get("new_password", "")
        if len(new) < 8:
            return jsonify({"success": False, "error": "Password must be at least 8 characters"}), 400
        store.change_password(uid, new)
        store.revoke_all_refresh_tokens(uid)
        return jsonify({"success": True})

    # -- List users (admin) --
    @app.route("/api/admin/users", methods=["GET"])
    @permission_required("user:read")
    def list_users():
        claims    = get_jwt() or {}
        tenant_id = uuid.UUID(claims["tenant_id"])
        users     = store.list_users(tenant_id)
        return jsonify({"success": True, "users": users})

    # -- Assign role (admin) --
    @app.route("/api/admin/users/<user_id>/roles", methods=["POST"])
    @permission_required("user:assign_role")
    def assign_role(user_id: str):
        claims    = get_jwt() or {}
        tenant_id = uuid.UUID(claims["tenant_id"])
        data      = request.get_json() or {}
        role_name = data.get("role", "")
        if not role_name:
            return jsonify({"success": False, "error": "role required"}), 400
        caller_id = uuid.UUID(get_jwt_identity())
        store.assign_role(uuid.UUID(user_id), role_name, tenant_id, granted_by=caller_id)
        return jsonify({"success": True})

    # -- Auth status (drives first-run UI) --
    @app.route("/api/auth/status", methods=["GET"])
    def auth_status():
        slug   = request.args.get("tenant_slug", "_platform")
        tenant = store.get_or_create_tenant(slug, slug)
        return jsonify({"has_users": store.count_users(tenant["id"]) > 0})


# ---------------------------------------------------------------------------
# SQL Query routes
# ---------------------------------------------------------------------------

def _register_query_routes(app: Flask) -> None:

    @app.route("/sql-query", methods=["POST"])
    @permission_required("query:run")
    def sql_query():
        sa = app.extensions.get("sql_schema")
        sg = app.extensions.get("sql_generator")
        qe = app.extensions.get("sql_executor")
        if not all([sa, sg, qe]):
            return jsonify({"success": False, "error": "SQL feature not enabled"}), 503

        data     = request.get_json() or {}
        question = data.get("question", "").strip()
        if not question:
            return jsonify({"error": "No question provided"}), 400

        try:
            claims = get_jwt() or {}
            user_role = claims.get('role', 'viewer')
            schema_desc = sa.generate_schema_description()
            sql_result  = sg.process_question(question, schema_desc, user_role=user_role)
            if not sql_result["success"]:
                return jsonify(sql_result), 400

            exec_result = qe.execute_query(sql_result["sql"])
            if not exec_result["success"]:
                return jsonify({
                    "success": False,
                    "sql": sql_result["sql"],
                    "explanation": sql_result["explanation"],
                    "error": exec_result["error"],
                }), 500

            # Audit the query
            claims = get_jwt() or {}
            uid    = uuid.UUID(get_jwt_identity())
            tid    = uuid.UUID(claims.get("tenant_id", str(uid)))
            store  = app.extensions["user_store"]
            store.audit("query:run", tenant_id=tid, user_id=uid,
                        metadata={"question": question, "sql": sql_result["sql"],
                                  "rows": exec_result["row_count"]})

            fmt = qe.format_results(exec_result["rows"], exec_result["columns"])
            return jsonify({
                "success":        True,
                "sql":            sql_result["sql"],
                "explanation":    sql_result["explanation"],
                "results":        fmt["formatted_rows"],
                "columns":        exec_result["columns"],
                "row_count":      exec_result["row_count"],
                "execution_time": exec_result["execution_time"],
                "has_more":       exec_result.get("has_more", False),
            })
        except Exception as exc:
            return jsonify({"success": False, "error": str(exc),
                            "traceback": traceback.format_exc()}), 500

    @app.route("/database-schema", methods=["GET"])
    @permission_required("schema:view")
    def get_schema():
        sa = app.extensions.get("sql_schema")
        if not sa:
            return jsonify({"success": False, "error": "SQL feature not enabled"}), 503
        return jsonify({
            "success":     True,
            "schema":      sa.get_schema_info(),
            "description": sa.generate_schema_description(),
        })

    @app.route("/sql-stats", methods=["GET"])
    @permission_required("query:history")
    def get_stats():
        qe = app.extensions.get("sql_executor")
        if not qe:
            return jsonify({"success": False, "error": "SQL feature not enabled"}), 503
        return jsonify({"success": True, "stats": qe.get_query_stats()})


    @app.route("/login")
    def login_page():
        return render_template("login.html")

    @app.route("/dashboard")
    def dashboard():
        return render_template("index.html")

    @app.route("/")
    def index():
        # Redirect to login if not authenticated, else to dashboard
        try:
            verify_jwt_in_request()
            return render_template("index.html")
        except:
            return render_template("login.html")


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

app = create_app()

if __name__ == "__main__":
    print("=" * 60)
    print("Mutual Funds NL-SQL Platform — Starting")
    print(f"  DB : {Config.POSTGRES_DB}@{Config.POSTGRES_HOST}:{Config.POSTGRES_PORT}")
    print(f"  LLM: {Config.SQL_LLM_MODEL} (local via Ollama @ {Config.OLLAMA_BASE_URL})")
    print("=" * 60)
    app.run(debug=Config.DEBUG, host=Config.HOST, port=Config.PORT)