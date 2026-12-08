"""
Flask Application — Cross-Lingual NL→SQL Workbench (Unified Backend + Frontend)
Serves the single frontend from ./frontend and exposes open NL→SQL & Evaluator APIs
(no login/auth required).
"""

from __future__ import annotations

import json
import sys
import traceback
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

from config import Config


FRONTEND_DIR = Path(__file__).parent / "frontend"
DEFAULT_DATASET_PATH = Path(__file__).parent / "benchmark" / "data" / "questions.json"


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

def create_app() -> Flask:
    app = Flask(
        __name__,
        static_folder=str(FRONTEND_DIR),
        static_url_path="",
    )
    app.config["SECRET_KEY"] = Config.SECRET_KEY

    # Allow cross-origin requests if frontend is opened from another port
    @app.after_request
    def _add_cors_headers(response):
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Authorization"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, PUT, DELETE, OPTIONS"
        return response

    # Validate & bootstrap directories
    try:
        Config.validate()
        Config.create_directories()
    except ValueError as e:
        print(f"❌ Configuration Error: {e}")
        sys.exit(1)

    # Register SQL query components
    _register_sql_components(app)

    # Register routes (single unified frontend + NL-SQL APIs)
    _register_routes(app)

    return app


# ---------------------------------------------------------------------------
# SQL query components
# ---------------------------------------------------------------------------

def _register_sql_components(app: Flask) -> None:
    app.extensions["sql_schema"] = None
    app.extensions["sql_generator"] = None
    app.extensions["sql_generators"] = {}
    app.extensions["sql_executor"] = None
    app.extensions["translator"] = None
    app.extensions["model_registry"] = []

    try:
        from packages.sql_query import IndicTranslator

        app.extensions["translator"] = IndicTranslator(
            ollama_base_url=Config.OLLAMA_BASE_URL,
            ollama_model=Config.TRANSLATOR_OLLAMA_MODEL,
            indic_model_name=Config.INDICTRANS2_MODEL,
            hf_token=Config.HF_TOKEN,
        )
    except Exception as exc:
        print(f"⚠️  Translator init warning: {exc}")

    if not Config.is_postgres_configured():
        print("ℹ️  SQL Query Feature: DISABLED (no PostgreSQL config)")
        return

    try:
        from packages.sql_query import QueryExecutor, SchemaAnalyzer, SQLGenerator
        from packages.benchmark.model_runner import (
            DEFAULT_BENCHMARK_MODELS, MODEL_CATALOGUE, ModelRunner,
        )

        sa = SchemaAnalyzer(
            host=Config.POSTGRES_HOST, port=Config.POSTGRES_PORT,
            database=Config.POSTGRES_DB, user=Config.POSTGRES_USER,
            password=Config.POSTGRES_PASSWORD,
        )

        # Check all 5 configured models via Ollama /api/tags (zero VRAM swap)
        installed = ModelRunner.get_ollama_installed_models(Config.OLLAMA_BASE_URL)
        registry = []
        for tag in DEFAULT_BENCHMARK_MODELS:
            meta = MODEL_CATALOGUE.get(tag, {})
            avail = (
                (tag in installed or f"{tag}:latest" in installed)
                if installed is not None
                else (tag == Config.SQL_LLM_MODEL)
            )
            registry.append({
                "tag": tag,
                "display_name": meta.get("display_name", tag),
                "family": meta.get("family", "Ollama"),
                "vram_gb": meta.get("vram_gb"),
                "num_ctx": meta.get("num_ctx", 8192),
                "num_predict": meta.get("num_predict", 512),
                "available": avail,
                "is_default": tag == Config.SQL_LLM_MODEL,
            })

        sg = SQLGenerator(
            model_name=Config.SQL_LLM_MODEL,
            ollama_base_url=Config.OLLAMA_BASE_URL,
        )
        if installed is None:
            hc = sg.health_check()
            if not hc.get("ok"):
                raise RuntimeError(
                    f"Ollama health-check failed: {hc.get('error')} — {hc.get('hint', '')}"
                )
        elif not any(m["available"] for m in registry):
            raise RuntimeError(
                "None of the configured Ollama models are pulled. Run e.g.: ollama pull qwen2.5-coder:7b"
            )

        qe = QueryExecutor(
            host=Config.POSTGRES_HOST, port=Config.POSTGRES_PORT,
            database=Config.POSTGRES_DB, user=Config.POSTGRES_USER,
            password=Config.POSTGRES_PASSWORD,
            timeout=Config.SQL_QUERY_TIMEOUT, max_rows=Config.SQL_MAX_ROWS,
        )
        sa.connect()
        sa.disconnect()

        app.extensions["sql_schema"] = sa
        app.extensions["sql_generator"] = sg
        app.extensions["sql_generators"] = {Config.SQL_LLM_MODEL: sg}
        app.extensions["sql_executor"] = qe
        app.extensions["model_registry"] = registry

        avail_count = sum(1 for m in registry if m["available"])
        print(f"✅ SQL Query Feature: ENABLED  (db={Config.POSTGRES_DB}, models={avail_count}/{len(registry)})")
        for m in registry:
            mark = "✅" if m["available"] else "❌"
            print(f"   {mark} {m['display_name']} ({m['tag']})")
    except Exception as exc:
        print(f"⚠️  SQL Query Feature: DISABLED — {exc}")


def _get_or_create_generator(app: Flask, model_tag: str):
    """Return cached SQLGenerator for any requested Ollama model tag."""
    generators = app.extensions.setdefault("sql_generators", {})
    if model_tag not in generators:
        from packages.sql_query import SQLGenerator
        from packages.benchmark.model_runner import MODEL_CATALOGUE

        meta = MODEL_CATALOGUE.get(model_tag, {})
        generators[model_tag] = SQLGenerator(
            model_name=model_tag,
            ollama_base_url=Config.OLLAMA_BASE_URL,
            num_ctx=meta.get("num_ctx", 8192),
            num_predict=meta.get("num_predict", 512),
        )
    return generators[model_tag]


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

def _register_routes(app: Flask) -> None:

    @app.route("/")
    def index():
        return send_from_directory(str(FRONTEND_DIR), "index.html")

    @app.route("/api/health", methods=["GET"])
    def health():
        sa = app.extensions.get("sql_schema")
        sg = app.extensions.get("sql_generator")
        qe = app.extensions.get("sql_executor")
        registry = app.extensions.get("model_registry", [])
        return jsonify({
            "success": True,
            "sql_enabled": all([sa, sg, qe]),
            "database": Config.POSTGRES_DB,
            "model": Config.SQL_LLM_MODEL,
            "models_available": sum(1 for m in registry if m.get("available")),
            "models_total": len(registry),
        })

    @app.route("/api/models", methods=["GET"])
    def list_models():
        from packages.benchmark.model_runner import ModelRunner

        registry = app.extensions.get("model_registry", [])
        installed = ModelRunner.get_ollama_installed_models(Config.OLLAMA_BASE_URL)
        if installed is not None:
            for m in registry:
                tag = m["tag"]
                m["available"] = tag in installed or f"{tag}:latest" in installed
        return jsonify({
            "success": True,
            "default_model": Config.SQL_LLM_MODEL,
            "models": registry,
        })

    @app.route("/api/questions", methods=["GET"])
    def get_questions():
        if not DEFAULT_DATASET_PATH.exists():
            return jsonify({"success": True, "questions": []})
        questions = json.loads(DEFAULT_DATASET_PATH.read_text(encoding="utf-8"))
        return jsonify({"success": True, "questions": questions})

    @app.route("/translate", methods=["POST"])
    def translate_text():
        translator = app.extensions.get("translator")
        if not translator:
            return jsonify({"success": False, "error": "Translator not initialized"}), 503

        data = request.get_json() or {}
        text = (data.get("text") or "").strip()
        if not text and isinstance(data.get("sentences"), list) and data["sentences"]:
            text = str(data["sentences"][0]).strip()
        if not text:
            return jsonify({"success": False, "error": "text is required"}), 400

        src_lang = (data.get("src_lang") or "kan_Knda").strip()
        tgt_lang = (data.get("tgt_lang") or "eng_Latn").strip()
        provider = (data.get("provider") or "auto").strip()
        hf_model = (data.get("hf_model") or "").strip() or None

        auth_header = request.headers.get("Authorization", "")
        api_token = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else None

        try:
            res = translator.translate(
                text=text,
                src_lang=src_lang,
                tgt_lang=tgt_lang,
                provider=provider,
                api_token=api_token,
                hf_model=hf_model,
            )
            return jsonify({"success": True, **res})
        except Exception as exc:
            return jsonify({"success": False, "error": str(exc)}), 500

    @app.route("/sql-query", methods=["POST"])
    def sql_query():
        sa = app.extensions.get("sql_schema")
        sg = app.extensions.get("sql_generator")
        qe = app.extensions.get("sql_executor")
        if not all([sa, sg, qe]):
            return jsonify({"success": False, "error": "SQL feature not enabled"}), 503

        data = request.get_json() or {}
        question = data.get("question", "").strip()
        if not question:
            return jsonify({"success": False, "error": "No question provided"}), 400
        requested_model = (data.get("model") or "").strip()
        active_sg = (
            _get_or_create_generator(app, requested_model)
            if requested_model and requested_model != "active_backend"
            else sg
        )

        try:
            schema_desc = sa.generate_schema_description()
            sql_result = active_sg.process_question(
                question,
                schema_desc,
                user_role="analyst",
                query_executor=qe,
                schema_analyzer=sa,
                max_repairs=2,
            )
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

            fmt = qe.format_results(exec_result["rows"], exec_result["columns"])
            return jsonify({
                "success": True,
                "sql": sql_result["sql"],
                "explanation": sql_result["explanation"],
                "results": fmt["formatted_rows"],
                "columns": exec_result["columns"],
                "row_count": exec_result["row_count"],
                "execution_time": exec_result["execution_time"],
                "has_more": exec_result.get("has_more", False),
            })
        except Exception as exc:
            return jsonify({
                "success": False,
                "error": str(exc),
                "traceback": traceback.format_exc(),
            }), 500

    @app.route("/api/evaluate", methods=["POST"])
    def evaluate_queries():
        sa = app.extensions.get("sql_schema")
        qe = app.extensions.get("sql_executor")
        if not all([sa, qe]):
            return jsonify({"success": False, "error": "SQL feature not enabled"}), 503

        data = request.get_json() or {}
        questions_map = data.get("questions") or {}
        if not isinstance(questions_map, dict) or not questions_map:
            return jsonify({"success": False, "error": "questions dict required"}), 400

        gold_sql = (data.get("gold_sql") or "").strip()
        registry = app.extensions.get("model_registry", [])
        avail_tags = [m["tag"] for m in registry if m.get("available")] or [Config.SQL_LLM_MODEL]

        requested_models = data.get("models")
        if isinstance(requested_models, list) and requested_models:
            model_tags = []
            for m in requested_models:
                tag = Config.SQL_LLM_MODEL if m == "active_backend" else str(m).strip()
                if tag == "all":
                    for t in avail_tags:
                        if t not in model_tags:
                            model_tags.append(t)
                elif tag and tag not in model_tags:
                    model_tags.append(tag)
        else:
            requested_model = (data.get("model") or "").strip()
            if requested_model == "all":
                model_tags = list(avail_tags)
            else:
                model_tags = [
                    Config.SQL_LLM_MODEL
                    if not requested_model or requested_model == "active_backend"
                    else requested_model
                ]

        if not model_tags:
            model_tags = [Config.SQL_LLM_MODEL]

        try:
            from packages.benchmark.model_runner import ModelResult
            from packages.benchmark.evaluator import Evaluator

            schema_desc = sa.generate_schema_description()
            evaluator = Evaluator(qe)
            results_by_model = {}

            for model_tag in model_tags:
                gen = _get_or_create_generator(app, model_tag)
                model_out = {}
                for lang, q_text in questions_map.items():
                    text = (q_text or "").strip()
                    if not text:
                        continue
                    gen_res = gen.generate_and_validate(
                        question=text,
                        schema_description=schema_desc,
                        user_role="analyst",
                        query_executor=qe,
                        schema_analyzer=sa,
                        max_repairs=2,
                    )
                    mr = ModelResult(
                        question_id="UI",
                        language=lang,
                        model_tag=model_tag,
                        model_name=model_tag,
                        question_text=text,
                        generated_sql=gen_res["sql"],
                        is_valid_sql=gen_res["valid"],
                        validation_error=gen_res["validation_error"],
                        latency_seconds=gen_res["latency_seconds"],
                        error=gen_res["error"],
                        raw_response=gen_res["raw_response"],
                    )

                    rows = []
                    columns = []
                    row_count = 0
                    exec_match = None
                    exact_match = False
                    partial_match = 0.0
                    exec_error = mr.error or mr.validation_error

                    if mr.generated_sql and mr.is_valid_sql:
                        if gold_sql:
                            er, m_rows = evaluator.evaluate_one(mr, gold_sql)
                            exec_match = er.execution_match
                            exact_match = er.exact_match
                            partial_match = er.partial_match
                            exec_error = er.execution_error
                            if m_rows is not None:
                                cols = list(m_rows[0].keys()) if m_rows else []
                                fmt = qe.format_results(m_rows, cols)
                                rows = fmt["formatted_rows"]
                                columns = cols
                                row_count = len(m_rows)
                        else:
                            exec_res = qe.execute_query(mr.generated_sql)
                            if exec_res.get("success"):
                                fmt = qe.format_results(exec_res["rows"], exec_res["columns"])
                                rows = fmt["formatted_rows"]
                                columns = exec_res["columns"]
                                row_count = exec_res["row_count"]
                            else:
                                exec_error = exec_res.get("error")

                    model_out[lang] = {
                        "model": model_tag,
                        "generated_sql": mr.generated_sql or "",
                        "is_valid_sql": mr.is_valid_sql,
                        "exact_match": exact_match,
                        "partial_match": partial_match,
                        "execution_match": exec_match,
                        "explanation": "",
                        "rows": rows,
                        "columns": columns,
                        "row_count": row_count,
                        "latency_seconds": mr.latency_seconds,
                        "error": exec_error,
                    }
                results_by_model[model_tag] = model_out

            primary_model = model_tags[0]
            return jsonify({
                "success": True,
                "model": primary_model,
                "models": model_tags,
                "results": results_by_model.get(primary_model, {}),
                "results_by_model": results_by_model,
            })
        except Exception as exc:
            return jsonify({"success": False, "error": str(exc)}), 500

    @app.route("/database-schema", methods=["GET"])
    def get_schema():
        sa = app.extensions.get("sql_schema")
        if not sa:
            return jsonify({"success": False, "error": "SQL feature not enabled"}), 503
        return jsonify({
            "success": True,
            "schema": sa.get_schema_info(),
            "description": sa.generate_schema_description(),
        })

    @app.route("/sql-stats", methods=["GET"])
    def get_stats():
        qe = app.extensions.get("sql_executor")
        if not qe:
            return jsonify({"success": False, "error": "SQL feature not enabled"}), 503
        return jsonify({"success": True, "stats": qe.get_query_stats()})


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

app = create_app()

if __name__ == "__main__":
    print("=" * 60)
    print("Cross-Lingual NL-SQL Workbench — Starting")
    print(f"  DB : {Config.POSTGRES_DB}@{Config.POSTGRES_HOST}:{Config.POSTGRES_PORT}")
    print(f"  LLM: {Config.SQL_LLM_MODEL} (local via Ollama @ {Config.OLLAMA_BASE_URL})")
    print("  UI : http://localhost:5000")
    print("=" * 60)
    app.run(debug=Config.DEBUG, host=Config.HOST, port=Config.PORT)
