"""
Multi-Model Inference Engine
============================
Runs the same NL question independently through every configured local model.
Delegates SQL generation, cleaning, 9-layer validation, and optional execution-guided
repair directly to the shared `SQLGenerator` pipeline (single source of truth).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Set

import requests
from langchain_ollama import ChatOllama

from packages.sql_query.sql_generator import SQLGenerator

logger = logging.getLogger(__name__)

# Single source of truth for the 5 benchmark / workbench models
DEFAULT_BENCHMARK_MODELS: List[str] = [
    "qwen2.5-coder:7b",
    "deepseek-coder:6.7b",
    "gemma3:12b",
    "llama3.1:8b",
    "sqlcoder:7b",
]


# ---------------------------------------------------------------------------
# Model catalogue
# ---------------------------------------------------------------------------
MODEL_CATALOGUE: Dict[str, dict] = {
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
        "vram_gb":      22.0,
        "num_ctx":      8192,
        "num_predict":  512,
    },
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
    question_id:      str
    language:         str
    model_tag:        str
    model_name:       str
    question_text:    str
    generated_sql:    Optional[str]
    is_valid_sql:     bool
    validation_error: Optional[str]
    latency_seconds:  float
    error:            Optional[str]
    raw_response:     str = ""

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
    Runs benchmark questions through one or more local Ollama models
    using the shared SQLGenerator engine.
    """

    def __init__(
        self,
        models:              List[str],
        schema_description:  str,
        ollama_base_url:     str = "http://localhost:11434",
        user_role:           str = "analyst",
        query_executor=None,
        schema_analyzer=None,
        enable_repair:       bool = False,
        translator_model:    Optional[str] = None,
    ):
        self.models             = models
        self.schema_description = schema_description
        self.ollama_base_url    = ollama_base_url
        self.user_role          = user_role
        self.query_executor     = query_executor
        self.schema_analyzer    = schema_analyzer
        self.enable_repair      = enable_repair and (query_executor is not None)
        self.translator_model   = translator_model

        self._generators: Dict[str, SQLGenerator] = {}
        self._translator_llm: Optional[ChatOllama] = None
        self._translation_cache: Dict[str, str] = {}

    # ------------------------------------------------------------------
    def _get_generator(self, model_tag: str) -> SQLGenerator:
        """Return cached SQLGenerator configured for the requested Ollama model tag."""
        if model_tag not in self._generators:
            meta = MODEL_CATALOGUE.get(model_tag, {})
            self._generators[model_tag] = SQLGenerator(
                model_name=model_tag,
                ollama_base_url=self.ollama_base_url,
                num_ctx=meta.get("num_ctx", 8192),
                num_predict=meta.get("num_predict", 512),
            )
        return self._generators[model_tag]

    # ------------------------------------------------------------------
    def _translate_question(self, question_text: str, language: str) -> str:
        """Optionally translate non-English questions to English using translator_model."""
        if not self.translator_model or language.lower() == "english":
            return question_text
        cache_key = f"{language}:{question_text}"
        if cache_key in self._translation_cache:
            return self._translation_cache[cache_key]
        try:
            if self._translator_llm is None:
                self._translator_llm = ChatOllama(
                    model=self.translator_model,
                    base_url=self.ollama_base_url,
                    temperature=0,
                    num_gpu=-1,
                    num_ctx=2048,
                    num_predict=256,
                )
            prompt = (
                "Translate the following database question (in Kannada or Kanglish) into clear English. "
                "Preserve all numbers, names, and technical terms exactly. Output ONLY the translation.\n\n"
                f"Question: {question_text}\nEnglish:"
            )
            resp = self._translator_llm.invoke(prompt)
            translated = (resp.content or "").strip()
            if translated:
                self._translation_cache[cache_key] = translated
                return translated
        except Exception as exc:
            logger.warning(f"Translation fallback to original ({exc})")
        return question_text

    # ------------------------------------------------------------------
    def run_one(
        self,
        question_id:   str,
        question_text: str,
        language:      str,
        model_tag:     str,
    ) -> ModelResult:
        """Run one (question, language, model) combination through SQLGenerator."""
        meta       = MODEL_CATALOGUE.get(model_tag, {})
        model_name = meta.get("display_name", model_tag)

        effective_question = self._translate_question(question_text, language)
        gen = self._get_generator(model_tag)
        res = gen.generate_and_validate(
            question=effective_question,
            schema_description=self.schema_description,
            user_role=self.user_role,
            query_executor=self.query_executor,
            schema_analyzer=self.schema_analyzer,
            max_repairs=2 if self.enable_repair else 0,
        )

        return ModelResult(
            question_id=question_id,
            language=language,
            model_tag=model_tag,
            model_name=model_name,
            question_text=question_text,
            generated_sql=res["sql"],
            is_valid_sql=res["valid"],
            validation_error=res["validation_error"],
            latency_seconds=res["latency_seconds"],
            error=res["error"],
            raw_response=res["raw_response"],
        )

    # ------------------------------------------------------------------
    def run_question(self, question, languages: List[str]) -> List[ModelResult]:
        """Run all (language × model) combinations for one question."""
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
    def run_all(self, questions: List, languages: List[str]) -> List[ModelResult]:
        """Run all (model × question × language) combinations grouped by model to keep VRAM hot."""
        results: List[ModelResult] = []
        for m_idx, model_tag in enumerate(self.models, 1):
            meta = MODEL_CATALOGUE.get(model_tag, {})
            name = meta.get("display_name", model_tag)
            print(f"\n🤖 [{m_idx}/{len(self.models)}] Model: {name} ({model_tag})")
            for q in questions:
                for language in languages:
                    q_text = q.get_text(language)
                    print(f"  [{q.id}] lang={language:<10} ", end="", flush=True)
                    result = self.run_one(q.id, q_text, language, model_tag)
                    status = "✓" if result.is_valid_sql else "✗"
                    print(f"{status}  {result.latency_seconds:.1f}s")
                    results.append(result)
        return results

    # ------------------------------------------------------------------
    @staticmethod
    def get_ollama_installed_models(ollama_base_url: str = "http://localhost:11434") -> Optional[Set[str]]:
        """Query Ollama GET /api/tags without loading models into VRAM. Returns None if unreachable."""
        base = (ollama_base_url or "http://localhost:11434").rstrip("/")
        try:
            resp = requests.get(f"{base}/api/tags", timeout=5)
            if not resp.ok:
                return None
            data = resp.json() or {}
            tags: Set[str] = set()
            for m in data.get("models", []):
                name = (m.get("name") or "").strip()
                if name:
                    tags.add(name)
                    if name.endswith(":latest"):
                        tags.add(name[:-7])
            return tags
        except Exception:
            return None

    def check_models_available(self) -> Dict[str, bool]:
        """
        Check which models are pulled in Ollama via /api/tags (zero VRAM swap),
        falling back to per-model health_check() only if /api/tags is unavailable.
        """
        installed = self.get_ollama_installed_models(self.ollama_base_url)
        if installed is not None:
            return {
                tag: (tag in installed or f"{tag}:latest" in installed)
                for tag in self.models
            }
        availability = {}
        for model_tag in self.models:
            hc = self._get_generator(model_tag).health_check()
            availability[model_tag] = bool(hc.get("ok"))
        return availability
