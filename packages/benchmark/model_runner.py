"""
Multi-Model Inference Engine
============================
Runs the same NL question independently through every configured local model.

Each model runs via Ollama (local, GPU-accelerated).
Models are defined in config — no code changes needed to add/remove a model.

Flow per (question, language, model):
  1. Build prompt  (schema context + question)
  2. Call Ollama
  3. Clean & validate SQL  (re-uses existing SQLGenerator security layers)
  4. Return ModelResult
"""

from __future__ import annotations

import time
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from langchain_ollama import ChatOllama
from langchain_core.prompts import ChatPromptTemplate

from packages.sql_query.sql_generator import SQLGenerator

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Model catalogue
# Each entry: (ollama_tag, display_name, num_ctx, num_predict)
# All models listed fit within 24 GB VRAM when loaded one at a time.
# ---------------------------------------------------------------------------
MODEL_CATALOGUE: Dict[str, dict] = {
    # ── Qwen 2.5 Coder family ──────────────────────────────────────────
    "qwen2.5-coder:7b": {
        "display_name": "Qwen2.5-Coder 7B",
        "family":       "Qwen",
        "vram_gb":      4.7,
        "num_ctx":      8192,
        "num_predict":  512,
    },
    "qwen2.5-coder:14b": {
        "display_name": "Qwen2.5-Coder 14B",
        "family":       "Qwen",
        "vram_gb":      9.0,
        "num_ctx":      8192,
        "num_predict":  512,
    },
    "qwen2.5-coder:32b": {
        "display_name": "Qwen2.5-Coder 32B",
        "family":       "Qwen",
        "vram_gb":      19.0,
        "num_ctx":      8192,
        "num_predict":  512,
    },
    # ── DeepSeek Coder family ──────────────────────────────────────────
    "deepseek-coder-v2:16b": {
        "display_name": "DeepSeek-Coder-V2 16B",
        "family":       "DeepSeek",
        "vram_gb":      9.1,
        "num_ctx":      8192,
        "num_predict":  512,
    },
    "deepseek-coder:6.7b": {
        "display_name": "DeepSeek-Coder 6.7B",
        "family":       "DeepSeek",
        "vram_gb":      3.8,
        "num_ctx":      8192,
        "num_predict":  512,
    },
    # ── Gemma family ───────────────────────────────────────────────────
    "gemma3:12b": {
        "display_name": "Gemma 3 12B",
        "family":       "Gemma",
        "vram_gb":      7.5,
        "num_ctx":      8192,
        "num_predict":  512,
    },
    "gemma3:27b": {
        "display_name": "Gemma 3 27B",
        "family":       "Gemma",
        "vram_gb":      17.0,
        "num_ctx":      8192,
        "num_predict":  512,
    },
    # ── GPT-OSS slot (Llama 3 as default open-weight GPT-class model) ──
    "llama3.1:8b": {
        "display_name": "Llama 3.1 8B (GPT-OSS)",
        "family":       "GPT-OSS",
        "vram_gb":      4.9,
        "num_ctx":      8192,
        "num_predict":  512,
    },
    "llama3.1:70b": {
        "display_name": "Llama 3.1 70B (GPT-OSS)",
        "family":       "GPT-OSS",
        "vram_gb":      22.0,   # Needs quantisation — fits 24 GB in Q4
        "num_ctx":      8192,
        "num_predict":  512,
    },
    # ── SQL-specialist (Defog SQLCoder) ───────────────────────────────
    "sqlcoder:7b": {
        "display_name": "SQLCoder 7B",
        "family":       "SQLCoder",
        "vram_gb":      4.1,
        "num_ctx":      8192,
        "num_predict":  512,
    },
}


@dataclass
class ModelResult:
    """Result of one model on one (question_id, language) combination."""
    question_id:    str
    language:       str               # english | kanglish | kannada
    model_tag:      str               # Ollama model tag
    model_name:     str               # Human-readable name
    question_text:  str               # Actual text sent to the model
    generated_sql:  Optional[str]     # None if model/security blocked it
    is_valid_sql:   bool              # Passed all security/syntax layers
    validation_error: Optional[str]  # Reason if not valid
    latency_seconds: float            # Wall-clock time for LLM call
    error:          Optional[str]     # Exception message if inference failed
    raw_response:   str = ""          # Raw model output (before cleaning)

    def as_dict(self) -> dict:
        return {
            "question_id":      self.question_id,
            "language":         self.language,
            "model_tag":        self.model_tag,
            "model_name":       self.model_name,
            "question_text":    self.question_text,
            "generated_sql":    self.generated_sql,
            "is_valid_sql":     self.is_valid_sql,
            "validation_error": self.validation_error,
            "latency_seconds":  round(self.latency_seconds, 3),
            "error":            self.error,
        }


class ModelRunner:
    """
    Runs benchmark questions through one or more local Ollama models.

    Usage
    -----
    runner = ModelRunner(
        models=["qwen2.5-coder:7b", "deepseek-coder:6.7b", "gemma3:12b"],
        schema_description=sa.generate_schema_description(),
        ollama_base_url="http://localhost:11434",
    )
    results = runner.run_question(question, languages=["english", "kanglish", "kannada"])
    """

    # Shared prompt template — identical for all models
    PROMPT_TEMPLATE = """You are a PostgreSQL expert. Convert the user's question (which may be in English, Kanglish/code-mixed Kannada-English, or Kannada script) into a valid PostgreSQL SELECT query using ONLY the tables and columns in the schema below.

Database Schema:
{schema}

RULES:
- Output ONLY the SQL query. No explanation, no markdown fences, no commentary.
- Use only SELECT statements (or WITH ... SELECT).
- Double-check every table alias and column name against the CREATE TABLE schema above.
- Do NOT access: users, roles, permissions, tenants, audit_logs, refresh_tokens, sessions.
- Use LIMIT 20 if the question does not specify a row count.
- Handle NULL values with IS NULL / IS NOT NULL / COALESCE where appropriate.
- If the question cannot be answered from the schema, output exactly: BLOCKED_QUERY

Question: {question}

SQL:"""

    REPAIR_TEMPLATE = """The PostgreSQL query you generated failed with an error. Fix the SQL using ONLY tables and columns from the schema.

Database Schema:
{schema}

Original Question: {question}
Failed SQL: {failed_sql}
PostgreSQL Error: {pg_error}

Output ONLY the corrected PostgreSQL SELECT query (no explanation, no markdown):"""

    TRANSLATE_TEMPLATE = """Translate the following database question (in Kannada or Kanglish/code-mixed Kannada-English) into clear, concise English while preserving all numbers, names, and technical terms exactly. Output ONLY the English translation.

Question: {question}

English translation:"""

    def __init__(
        self,
        models:              List[str],
        schema_description:  str,
        ollama_base_url:     str = "http://localhost:11434",
        user_role:           str = "analyst",
        query_executor=None,
        enable_repair:       bool = False,
        translator_model:    Optional[str] = None,
    ):
        """
        Args:
            models:             List of Ollama model tags to benchmark.
            schema_description: Pre-generated schema text from SchemaAnalyzer.
            ollama_base_url:    Ollama server URL.
            user_role:          Role for security-layer validation.
            query_executor:     Optional QueryExecutor for 1-step error-guided repair.
            enable_repair:      If True and query_executor is set, retry once on PG error.
            translator_model:   Optional Ollama tag (e.g. 'gemma3:12b') to normalise
                                non-English questions into English before SQL generation.
        """
        self.models             = models
        self.schema_description = schema_description
        self.ollama_base_url    = ollama_base_url
        self.user_role          = user_role
        self.query_executor     = query_executor
        self.enable_repair      = enable_repair and (query_executor is not None)
        self.translator_model   = translator_model
        self.prompt_tmpl        = ChatPromptTemplate.from_template(self.PROMPT_TEMPLATE)
        self.repair_tmpl        = ChatPromptTemplate.from_template(self.REPAIR_TEMPLATE)
        self.translate_tmpl     = ChatPromptTemplate.from_template(self.TRANSLATE_TEMPLATE)

        # Reuse SQLGenerator only for its validation + cleaning logic
        # (we bypass its own LLM and call each model directly)
        self._validator = SQLGenerator(
            model_name=models[0] if models else "qwen2.5-coder:7b",
            ollama_base_url=ollama_base_url,
        )

        # Build one ChatOllama client per model (lazy — loaded on first use)
        self._llm_cache: Dict[str, ChatOllama] = {}
        self._translation_cache: Dict[str, str] = {}

    # ------------------------------------------------------------------
    def _get_llm(self, model_tag: str) -> ChatOllama:
        """Return (cached) ChatOllama for the given model tag."""
        if model_tag not in self._llm_cache:
            meta = MODEL_CATALOGUE.get(model_tag, {})
            self._llm_cache[model_tag] = ChatOllama(
                model=model_tag,
                base_url=self.ollama_base_url,
                temperature=0,
                num_gpu=-1,
                num_ctx=meta.get("num_ctx", 8192),
                num_predict=meta.get("num_predict", 512),
                repeat_penalty=1.1,
            )
        return self._llm_cache[model_tag]

    # ------------------------------------------------------------------
    def _infer(self, model_tag: str, question_text: str) -> Tuple[str, float, Optional[str]]:
        """
        Call one model and return (raw_response, latency_seconds, error).
        """
        llm = self._get_llm(model_tag)
        prompt = self.prompt_tmpl.format(
            schema=self.schema_description,
            question=question_text,
        )
        t0 = time.time()
        try:
            resp = llm.invoke(prompt)
            return (resp.content or "").strip(), round(time.time() - t0, 3), None
        except Exception as exc:
            return "", round(time.time() - t0, 3), str(exc)

    # ------------------------------------------------------------------
    def _translate_question(self, question_text: str, language: str) -> str:
        """Translate non-English questions into English using translator_model (cached)."""
        if not self.translator_model or language.lower() == "english":
            return question_text
        cache_key = f"{language}:{question_text}"
        if cache_key in self._translation_cache:
            return self._translation_cache[cache_key]
        try:
            llm = self._get_llm(self.translator_model)
            prompt = self.translate_tmpl.format(question=question_text)
            resp = llm.invoke(prompt)
            translated = (resp.content or "").strip()
            if translated:
                self._translation_cache[cache_key] = translated
                return translated
        except Exception as exc:
            logger.warning(f"Translation fallback to original ({exc})")
        return question_text

    # ------------------------------------------------------------------
    def _repair_sql(
        self, model_tag: str, question_text: str, failed_sql: str, pg_error: str
    ) -> Tuple[str, float, Optional[str]]:
        """Attempt one error-guided SQL fix using PostgreSQL's error message."""
        llm = self._get_llm(model_tag)
        prompt = self.repair_tmpl.format(
            schema=self.schema_description,
            question=question_text,
            failed_sql=failed_sql,
            pg_error=pg_error,
        )
        t0 = time.time()
        try:
            resp = llm.invoke(prompt)
            return (resp.content or "").strip(), round(time.time() - t0, 3), None
        except Exception as exc:
            return "", round(time.time() - t0, 3), str(exc)

    # ------------------------------------------------------------------
    def run_one(
        self,
        question_id:   str,
        question_text: str,
        language:      str,
        model_tag:     str,
    ) -> ModelResult:
        """
        Run a single (question, language, model) combination.
        Returns a ModelResult with SQL, validity, and latency.
        """
        meta       = MODEL_CATALOGUE.get(model_tag, {})
        model_name = meta.get("display_name", model_tag)

        effective_question = self._translate_question(question_text, language)
        raw, latency, error = self._infer(model_tag, effective_question)

        if error:
            return ModelResult(
                question_id=question_id, language=language,
                model_tag=model_tag, model_name=model_name,
                question_text=question_text,
                generated_sql=None, is_valid_sql=False,
                validation_error=None,
                latency_seconds=latency, error=error, raw_response=raw,
            )

        # Clean SQL (strip markdown fences, etc.)
        cleaned = self._validator._clean_sql(raw)

        if cleaned is None:
            return ModelResult(
                question_id=question_id, language=language,
                model_tag=model_tag, model_name=model_name,
                question_text=question_text,
                generated_sql=None, is_valid_sql=False,
                validation_error="Model returned BLOCKED_QUERY or empty",
                latency_seconds=latency, error=None, raw_response=raw,
            )

        # Run full 9-layer security validation
        validation = self._validator.validate_sql(
            cleaned, original_question=effective_question, role=self.user_role
        )

        # Optional 1-step execution-guided repair on PostgreSQL error
        if self.enable_repair and validation["valid"] and self.query_executor is not None:
            exec_res = self.query_executor.execute_query(cleaned)
            if not exec_res.get("success") and exec_res.get("error"):
                rep_raw, rep_lat, rep_err = self._repair_sql(
                    model_tag, effective_question, cleaned, exec_res["error"]
                )
                latency = round(latency + rep_lat, 3)
                if not rep_err and rep_raw:
                    rep_cleaned = self._validator._clean_sql(rep_raw)
                    if rep_cleaned:
                        rep_val = self._validator.validate_sql(
                            rep_cleaned, original_question=effective_question, role=self.user_role
                        )
                        if rep_val["valid"]:
                            cleaned = rep_cleaned
                            validation = rep_val
                            raw = f"{raw}\n-- [REPAIRED] --\n{rep_raw}"

        return ModelResult(
            question_id=question_id, language=language,
            model_tag=model_tag, model_name=model_name,
            question_text=question_text,
            generated_sql=cleaned,
            is_valid_sql=validation["valid"],
            validation_error=validation.get("error"),
            latency_seconds=latency, error=None, raw_response=raw,
        )

    # ------------------------------------------------------------------
    def run_question(
        self,
        question,                   # BenchmarkQuestion
        languages: List[str],
    ) -> List[ModelResult]:
        """
        Run all (language × model) combinations for one question.
        Returns a flat list of ModelResult objects.
        """
        results = []
        for language in languages:
            q_text = question.get_text(language)
            for model_tag in self.models:
                meta = MODEL_CATALOGUE.get(model_tag, {})
                print(
                    f"  [{question.id}] lang={language:<10} "
                    f"model={meta.get('display_name', model_tag):<30} ",
                    end="", flush=True,
                )
                result = self.run_one(question.id, q_text, language, model_tag)
                status = "✓" if result.is_valid_sql else "✗"
                print(f"{status}  {result.latency_seconds:.1f}s")
                results.append(result)
        return results

    # ------------------------------------------------------------------
    def run_all(
        self,
        questions: List,
        languages: List[str],
    ) -> List[ModelResult]:
        """
        Run all (model × question × language) combinations, grouped by model so
        each Ollama model stays loaded in GPU VRAM instead of thrashing per question.
        """
        results: List[ModelResult] = []
        for m_idx, model_tag in enumerate(self.models, 1):
            meta = MODEL_CATALOGUE.get(model_tag, {})
            name = meta.get("display_name", model_tag)
            print(f"\n🤖 [{m_idx}/{len(self.models)}] Model: {name} ({model_tag})")
            for q in questions:
                for language in languages:
                    q_text = q.get_text(language)
                    print(
                        f"  [{q.id}] lang={language:<10} ",
                        end="", flush=True,
                    )
                    result = self.run_one(q.id, q_text, language, model_tag)
                    status = "✓" if result.is_valid_sql else "✗"
                    print(f"{status}  {result.latency_seconds:.1f}s")
                    results.append(result)
        return results

    # ------------------------------------------------------------------
    def check_models_available(self) -> Dict[str, bool]:
        """
        Quick ping of each model — returns {model_tag: is_available}.
        Run this before the benchmark to catch missing models early.
        """
        availability = {}
        for model_tag in self.models:
            try:
                llm = self._get_llm(model_tag)
                resp = llm.invoke("Reply OK")
                availability[model_tag] = bool((resp.content or "").strip())
            except Exception:
                availability[model_tag] = False
        return availability
