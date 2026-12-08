"""
Translation Module for Indic / Kannada / Kanglish -> English.

Supports three backends (auto-selected in priority order unless pinned):
  1. Local IndicTrans2 (AI4Bharat via `transformers` + `IndicTransToolkit`, if installed)
  2. Hugging Face Inference API (when an HF token is provided)
  3. Local Ollama LLM (e.g. `gemma3:12b`) — works out-of-the-box with zero extra installs
"""

from __future__ import annotations

import logging
import os
from typing import Dict, Optional

import requests
from langchain_ollama import ChatOllama

logger = logging.getLogger(__name__)

HF_INFERENCE_BASE = "https://router.huggingface.co/hf-inference/models"

FLORES_LANG_NAMES: Dict[str, str] = {
    "kan_Knda": "Kannada",
    "hin_Deva": "Hindi",
    "tam_Taml": "Tamil",
    "tel_Telu": "Telugu",
    "mal_Mlym": "Malayalam",
    "eng_Latn": "English",
}


class IndicTranslator:
    """Translates Indic / Kannada / Kanglish queries into English."""

    def __init__(
        self,
        ollama_base_url: str = "http://localhost:11434",
        ollama_model: str = "gemma3:12b",
        indic_model_name: str = "ai4bharat/indictrans2-indic-en-dist-200M",
        hf_token: Optional[str] = None,
    ):
        self.ollama_base_url = ollama_base_url
        self.ollama_model = os.getenv("TRANSLATOR_OLLAMA_MODEL", ollama_model)
        self.indic_model_name = os.getenv("INDICTRANS2_MODEL", indic_model_name)
        self.hf_token = hf_token or os.getenv("HF_TOKEN") or ""
        self._ollama_llm: Optional[ChatOllama] = None
        self._local_indic_bundle = None
        self._cache: Dict[str, Dict] = {}

    # ------------------------------------------------------------------
    # Provider helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _has_local_indictrans2() -> bool:
        try:
            import torch  # noqa: F401
            import transformers  # noqa: F401
            import IndicTransToolkit  # noqa: F401
            return True
        except Exception:
            return False

    def _get_ollama_llm(self) -> ChatOllama:
        if self._ollama_llm is None:
            self._ollama_llm = ChatOllama(
                model=self.ollama_model,
                base_url=self.ollama_base_url,
                temperature=0,
                num_gpu=-1,
                num_ctx=2048,
                num_predict=256,
            )
        return self._ollama_llm

    def _translate_via_local_indictrans2(self, text: str, src_lang: str, tgt_lang: str) -> str:
        import torch
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer
        try:
            from IndicTransToolkit.processor import IndicProcessor
        except ImportError:
            from IndicTransToolkit import IndicProcessor

        if self._local_indic_bundle is None:
            device = "cuda" if torch.cuda.is_available() else "cpu"
            hf_tok = self.hf_token or None
            tokenizer = AutoTokenizer.from_pretrained(
                self.indic_model_name, trust_remote_code=True, token=hf_tok
            )
            model = AutoModelForSeq2SeqLM.from_pretrained(
                self.indic_model_name, trust_remote_code=True, token=hf_tok
            ).to(device)
            ip = IndicProcessor(inference=True)
            self._local_indic_bundle = (tokenizer, model, ip, device)

        tokenizer, model, ip, device = self._local_indic_bundle
        batch = ip.preprocess_batch([text], src_lang=src_lang, tgt_lang=tgt_lang)
        inputs = tokenizer(
            batch,
            truncation=True,
            padding="longest",
            return_tensors="pt",
            return_attention_mask=True,
        ).to(device)

        with torch.no_grad():
            tokens = model.generate(**inputs, max_length=256, num_beams=4, use_cache=True)

        decoded = tokenizer.batch_decode(tokens, skip_special_tokens=True, clean_up_tokenization_spaces=True)
        out = ip.postprocess_batch(decoded, lang=tgt_lang)
        return (out[0] if out else "").strip()

    def _translate_via_hf(self, text: str, src_lang: str, tgt_lang: str, token: str, hf_model: Optional[str] = None) -> str:
        model_id = hf_model or self.indic_model_name
        url = f"{HF_INFERENCE_BASE}/{model_id}"
        resp = requests.post(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json={
                "inputs": text,
                "parameters": {"src_lang": src_lang, "tgt_lang": tgt_lang},
            },
            timeout=30,
        )
        data = resp.json() if resp.content else {}
        if not resp.ok:
            msg = data.get("error") if isinstance(data, dict) else f"HF HTTP {resp.status_code}"
            raise RuntimeError(str(msg))
        if isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, dict):
                return (first.get("translation_text") or first.get("translated_text") or "").strip()
        if isinstance(data, dict):
            return (data.get("translation_text") or data.get("translated_text") or "").strip()
        raise RuntimeError("Unexpected response from Hugging Face Inference API")

    def _translate_via_ollama(self, text: str, src_lang: str, tgt_lang: str) -> str:
        src_name = FLORES_LANG_NAMES.get(src_lang, "Kannada or Kanglish")
        tgt_name = FLORES_LANG_NAMES.get(tgt_lang, "English")
        prompt = (
            f"Translate the following {src_name} text (which may include code-mixed English technical terms) "
            f"into clear, natural {tgt_name}. Preserve all numbers, acronyms, and proper nouns exactly. "
            f"Output ONLY the translated text without quotes or commentary.\n\n"
            f"Text: {text}\n"
            f"{tgt_name}:"
        )
        llm = self._get_ollama_llm()
        resp = llm.invoke(prompt)
        translated = (resp.content or "").strip().strip('"').strip("'")
        if not translated:
            raise RuntimeError("Ollama returned an empty translation")
        return translated

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def translate(
        self,
        text: str,
        src_lang: str = "kan_Knda",
        tgt_lang: str = "eng_Latn",
        provider: str = "auto",
        api_token: Optional[str] = None,
        hf_model: Optional[str] = None,
    ) -> Dict[str, str]:
        """Translate `text` and return metadata dict compatible with /translate REST API."""
        clean_text = (text or "").strip()
        if not clean_text:
            raise ValueError("Input text cannot be empty.")

        cache_key = f"{provider}:{src_lang}:{tgt_lang}:{clean_text}"
        if cache_key in self._cache:
            return dict(self._cache[cache_key])

        token = (api_token or self.hf_token or "").strip()
        chosen = (provider or "auto").lower()

        if chosen == "indictrans2":
            if not self._has_local_indictrans2():
                raise RuntimeError(
                    "Local IndicTrans2 dependencies (torch, transformers, IndicTransToolkit) are not installed. "
                    "Install them or choose 'ollama' / 'huggingface' provider."
                )
            translated = self._translate_via_local_indictrans2(clean_text, src_lang, tgt_lang)
            used_provider = f"indictrans2 ({self.indic_model_name})"
        elif chosen == "ollama":
            translated = self._translate_via_ollama(clean_text, src_lang, tgt_lang)
            used_provider = f"ollama ({self.ollama_model})"
        elif chosen == "auto" and self._has_local_indictrans2():
            translated = self._translate_via_local_indictrans2(clean_text, src_lang, tgt_lang)
            used_provider = f"indictrans2 ({self.indic_model_name})"
        elif chosen == "huggingface":
            if not token:
                raise ValueError("Hugging Face token required for huggingface provider.")
            translated = self._translate_via_hf(clean_text, src_lang, tgt_lang, token, hf_model=hf_model)
            used_provider = f"huggingface ({hf_model or self.indic_model_name})"
        elif chosen == "auto" and token:
            try:
                translated = self._translate_via_hf(clean_text, src_lang, tgt_lang, token, hf_model=hf_model)
                used_provider = f"huggingface ({hf_model or self.indic_model_name})"
            except Exception as exc:
                logger.warning(f"HF translation failed ({exc}); falling back to Ollama ({self.ollama_model})")
                translated = self._translate_via_ollama(clean_text, src_lang, tgt_lang)
                used_provider = f"ollama ({self.ollama_model})"
        else:
            translated = self._translate_via_ollama(clean_text, src_lang, tgt_lang)
            used_provider = f"ollama ({self.ollama_model})"

        result = {
            "translated_text": translated,
            "src_lang": src_lang,
            "tgt_lang": tgt_lang,
            "provider": used_provider,
        }
        self._cache[cache_key] = result
        return dict(result)
