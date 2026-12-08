"""
Configuration Module — v2
All auth now lives in PostgreSQL (no more SQLite).
Supports multi-tenant deployments.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


class Config:
    # -----------------------------------------------------------------------
    # Directories
    # -----------------------------------------------------------------------
    BASE_DIR = Path(__file__).parent.parent

    # -----------------------------------------------------------------------
    # Flask / JWT
    # -----------------------------------------------------------------------
    DEBUG          = os.getenv("DEBUG", "False").lower() in ("true", "1", "yes")
    HOST           = os.getenv("HOST", "0.0.0.0")
    PORT           = int(os.getenv("PORT", "5000"))
    SECRET_KEY     = os.getenv("SECRET_KEY", "CHANGE-ME-IN-PRODUCTION")
    JWT_SECRET_KEY = os.getenv("JWT_SECRET_KEY", SECRET_KEY)

    # Access token lifetime (minutes); refresh token lifetime in days (see user_store.py)
    JWT_ACCESS_TOKEN_EXPIRES_MINUTES = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRES_MINUTES", "60"))

    # -----------------------------------------------------------------------
    # PostgreSQL  (single DB for auth + mutual funds data)
    # -----------------------------------------------------------------------
    POSTGRES_HOST     = os.getenv("POSTGRES_HOST", "localhost").strip()
    POSTGRES_PORT     = int(os.getenv("POSTGRES_PORT", "5432").strip())
    POSTGRES_DB       = os.getenv("POSTGRES_DB", "mf_platform").strip()
    POSTGRES_USER     = os.getenv("POSTGRES_USER", "").strip()
    POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "").strip()
    POSTGRES_SSLMODE  = os.getenv("POSTGRES_SSLMODE", "prefer").strip()

    # -----------------------------------------------------------------------
    # Bootstrap superadmin (first run only; ignored after first user exists)
    # -----------------------------------------------------------------------
    ADMIN_BOOTSTRAP_USERNAME = os.getenv("ADMIN_USERNAME", "")
    ADMIN_BOOTSTRAP_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
    ADMIN_BOOTSTRAP_TENANT   = os.getenv("ADMIN_TENANT_SLUG", "_platform")

    # -----------------------------------------------------------------------
    # LLM / NL→SQL  — LOCAL model via Ollama (no cloud API required)
    # Recommended model for RTX 4070 24 GB: qwen2.5-coder:7b
    # Fallback: sqlcoder:7b (SQL-specialist, slightly older)
    # -----------------------------------------------------------------------
    OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
    SQL_LLM_MODEL   = os.getenv("SQL_LLM_MODEL", "qwen2.5-coder:7b")

    # -----------------------------------------------------------------------
    # Translation (IndicTrans2 local/HF or Ollama fallback)
    # -----------------------------------------------------------------------
    INDICTRANS2_MODEL       = os.getenv("INDICTRANS2_MODEL", "ai4bharat/indictrans2-indic-en-dist-200M")
    HF_TOKEN                = os.getenv("HF_TOKEN", "").strip()
    TRANSLATOR_OLLAMA_MODEL = os.getenv("TRANSLATOR_OLLAMA_MODEL", "gemma3:12b")

    # -----------------------------------------------------------------------
    # Query safety
    # -----------------------------------------------------------------------
    SQL_QUERY_TIMEOUT = int(os.getenv("SQL_QUERY_TIMEOUT", "30"))
    SQL_MAX_ROWS      = int(os.getenv("SQL_MAX_ROWS", "1000"))
    SQL_ALLOW_WRITE   = False  # SELECT only

    # -----------------------------------------------------------------------
    # Helpers
    # -----------------------------------------------------------------------

    @classmethod
    def get_dsn(cls) -> str:
        return (
            f"host={cls.POSTGRES_HOST} port={cls.POSTGRES_PORT} "
            f"dbname={cls.POSTGRES_DB} user={cls.POSTGRES_USER} "
            f"password={cls.POSTGRES_PASSWORD} sslmode={cls.POSTGRES_SSLMODE}"
        )

    @classmethod
    def is_postgres_configured(cls) -> bool:
        return all([cls.POSTGRES_HOST, cls.POSTGRES_DB, cls.POSTGRES_USER, cls.POSTGRES_PASSWORD])

    @classmethod
    def validate(cls):
        errors = []
        if not cls.is_postgres_configured():
            errors.append("PostgreSQL credentials incomplete (POSTGRES_HOST/DB/USER/PASSWORD required)")
        if cls.SECRET_KEY == "CHANGE-ME-IN-PRODUCTION":
            print("⚠️  WARNING: Using default SECRET_KEY — set a strong key in .env for production")
        if errors:
            raise ValueError("; ".join(errors))

    @classmethod
    def create_directories(cls):
        (cls.BASE_DIR / "instance").mkdir(parents=True, exist_ok=True)
        (cls.BASE_DIR / "logs").mkdir(parents=True, exist_ok=True)