"""
Report Generator
================
Produces three output artefacts from evaluation results:

1. results/run_<timestamp>/results_raw.json      — every ModelResult
2. results/run_<timestamp>/evaluation.json        — every EvaluationResult
3. results/run_<timestamp>/summary.json           — aggregated metrics
4. results/run_<timestamp>/results.csv            — flat CSV of all evals
5. results/run_<timestamp>/report.md              — human-readable research report

The Markdown report is structured for direct inclusion in a research paper
(RQ1: Which model performs best? RQ2: Does language affect accuracy?
RQ3: Does an ensemble help?)
"""

from __future__ import annotations

import json
import csv
import os
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .model_runner import ModelResult, MODEL_CATALOGUE
from .evaluator    import EvaluationResult


class ReportGenerator:
    """
    Usage
    -----
    rg = ReportGenerator(output_dir="benchmark/results")
    run_dir = rg.save_run(
        model_results=..., eval_results=..., summary=...,
        config={"models": [...], "languages": [...], "questions_total": 200}
    )
    """

    def __init__(self, output_dir: str | Path = "benchmark/results"):
        self.output_dir = Path(output_dir)

    # ------------------------------------------------------------------
    def save_run(
        self,
        model_results: List[ModelResult],
        eval_results:  List[EvaluationResult],
        summary:       Dict,
        config:        Dict,
    ) -> Path:
        """Save all artefacts for one benchmark run. Returns the run directory."""
        ts      = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_dir = self.output_dir / f"run_{ts}"
        run_dir.mkdir(parents=True, exist_ok=True)

        self._save_json(run_dir / "results_raw.json",   [r.as_dict() for r in model_results])
        self._save_json(run_dir / "evaluation.json",    [r.as_dict() for r in eval_results])
        self._save_json(run_dir / "summary.json",        summary)
        self._save_json(run_dir / "config.json",         config)
        self._save_csv (run_dir / "results.csv",         eval_results)
        self._write_md (run_dir / "report.md",           model_results, eval_results, summary, config, ts)

        print(f"\n✅ Results saved → {run_dir}")
        print(f"   report.md  : {run_dir / 'report.md'}")
        print(f"   results.csv: {run_dir / 'results.csv'}")
        return run_dir

    # ------------------------------------------------------------------
    @staticmethod
    def _save_json(path: Path, data) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)

    # ------------------------------------------------------------------
    @staticmethod
    def _save_csv(path: Path, eval_results: List[EvaluationResult]) -> None:
        if not eval_results:
            return
        fieldnames = list(eval_results[0].as_dict().keys())
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for er in eval_results:
                writer.writerow(er.as_dict())

    # ------------------------------------------------------------------
    def _write_md(
        self,
        path:          Path,
        model_results: List[ModelResult],
        eval_results:  List[EvaluationResult],
        summary:       Dict,
        config:        Dict,
        ts:            str,
    ) -> None:
        lines = []
        a = lines.append   # shortcut

        # ── Title ─────────────────────────────────────────────────────
        a("# Benchmark Report — Multi-Model NL→SQL Evaluation")
        a(f"\n**Run:** `{ts}`  ")
        a(f"**Models tested:** {len(config.get('models', []))}  ")
        a(f"**Languages:** {', '.join(config.get('languages', []))}  ")
        a(f"**Questions:** {config.get('questions_total', '?')}  ")
        a("")

        # ── Overall summary ───────────────────────────────────────────
        a("---")
        a("## 1. Overall Summary\n")
        ov = summary.get("overall", {})
        a(f"| Metric | Value |")
        a(f"|--------|-------|")
        a(f"| Total evaluations    | {ov.get('total_questions', '?')} |")
        a(f"| Valid SQL Rate       | {self._pct(ov.get('valid_sql_rate'))} |")
        a(f"| Execution Rate       | {self._pct(ov.get('execution_rate'))} |")
        a(f"| Execution Accuracy   | {self._pct(ov.get('execution_accuracy'))} |")
        a(f"| Strict Exec Accuracy | {self._pct(ov.get('strict_execution_accuracy'))} |")
        a(f"| Exact Match Rate     | {self._pct(ov.get('exact_match_rate'))} |")
        a(f"| Partial Match (avg)  | {self._pct(ov.get('partial_match_avg'))} |")
        a(f"| Pairwise Agreement   | {self._pct(ov.get('pairwise_agreement'))} |")
        a(f"| Avg Latency          | {ov.get('avg_latency_s', '?')} s |")
        a("")

        # ── RQ1: Per-model comparison ─────────────────────────────────
        a("---")
        a("## 2. RQ1 — Which Model Performs Best?\n")
        a("*Metrics aggregated across all languages and questions.*\n")
        a("| Model | Valid SQL | Exec Rate | Exec Acc | Strict EX | Exact Match | Partial Match | Pairwise Agree | Avg Latency |")
        a("|-------|:---------:|:---------:|:--------:|:---------:|:-----------:|:-------------:|:--------------:|:-----------:|")
        by_model = summary.get("by_model", {})
        for model_tag, m in sorted(by_model.items(), key=lambda x: -(x[1].get("execution_accuracy") or 0)):
            meta = MODEL_CATALOGUE.get(model_tag, {})
            name = meta.get("display_name", model_tag)
            a(
                f"| {name} "
                f"| {self._pct(m.get('valid_sql_rate'))} "
                f"| {self._pct(m.get('execution_rate'))} "
                f"| {self._pct(m.get('execution_accuracy'))} "
                f"| {self._pct(m.get('strict_execution_accuracy'))} "
                f"| {self._pct(m.get('exact_match_rate'))} "
                f"| {self._pct(m.get('partial_match_avg'))} "
                f"| {self._pct(m.get('pairwise_agreement'))} "
                f"| {m.get('avg_latency_s', '?')} s |"
            )
        a("")

        # ── RQ2: Per-language comparison ──────────────────────────────
        a("---")
        a("## 3. RQ2 — Does Language (English / Kanglish / Kannada) Affect Accuracy?\n")
        a("*Metrics aggregated across all models per language.*\n")
        a("| Language | Valid SQL | Exec Acc | Exact Match | Avg Latency |")
        a("|----------|:---------:|:--------:|:-----------:|:-----------:|")
        by_lang = summary.get("by_language", {})
        for lang, m in by_lang.items():
            a(
                f"| {lang.capitalize()} "
                f"| {self._pct(m.get('valid_sql_rate'))} "
                f"| {self._pct(m.get('execution_accuracy'))} "
                f"| {self._pct(m.get('exact_match_rate'))} "
                f"| {m.get('avg_latency_s', '?')} s |"
            )
        a("")

        # ── RQ3: Per-model × language heat table ──────────────────────
        a("---")
        a("## 4. RQ3 — Model × Language Execution Accuracy Heat Table\n")
        by_ml = summary.get("by_model_language", {})
        languages = config.get("languages", ["english", "kanglish", "kannada"])
        header = "| Model | " + " | ".join(l.capitalize() for l in languages) + " |"
        sep    = "|-------|" + "|".join([":---------:"] * len(languages)) + "|"
        a(header); a(sep)
        for model_tag, lang_dict in by_ml.items():
            meta = MODEL_CATALOGUE.get(model_tag, {})
            name = meta.get("display_name", model_tag)
            row = f"| {name} |"
            for lang in languages:
                val = lang_dict.get(lang, {}).get("execution_accuracy")
                row += f" {self._pct(val)} |"
            a(row)
        a("")

        # ── Validity analysis ─────────────────────────────────────────
        a("---")
        a("## 5. SQL Validity Analysis\n")
        invalid = [r for r in model_results if not r.is_valid_sql and not r.error]
        if invalid:
            by_reason: Dict[str, int] = {}
            for r in invalid:
                reason = (r.validation_error or "unknown").split(":")[0][:60]
                by_reason[reason] = by_reason.get(reason, 0) + 1
            a("**Top rejection reasons:**\n")
            for reason, count in sorted(by_reason.items(), key=lambda x: -x[1])[:10]:
                a(f"- `{reason}` — {count} times")
        else:
            a("*All models produced valid SQL for all questions.*")
        a("")

        # ── Latency analysis ──────────────────────────────────────────
        a("---")
        a("## 6. Latency Analysis\n")
        a("| Model | Min (s) | Max (s) | Avg (s) |")
        a("|-------|:-------:|:-------:|:-------:|")
        from collections import defaultdict
        lat_by_model: Dict[str, List[float]] = defaultdict(list)
        for r in model_results:
            lat_by_model[r.model_tag].append(r.latency_seconds)
        for model_tag, lats in lat_by_model.items():
            meta = MODEL_CATALOGUE.get(model_tag, {})
            name = meta.get("display_name", model_tag)
            a(
                f"| {name} "
                f"| {min(lats):.2f} "
                f"| {max(lats):.2f} "
                f"| {sum(lats)/len(lats):.2f} |"
            )
        a("")

        # ── Conclusions / open questions ──────────────────────────────
        a("---")
        a("## 7. Findings & Open Questions\n")
        a("> *(Auto-generated placeholder — fill in your analysis after reviewing the tables above.)*\n")
        a("- **Best model overall:** *(to be filled)*")
        a("- **Language impact:** *(Does Kannada input hurt accuracy more than Kanglish?)*")
        a("- **Ensemble potential:** *(If top-2 models agree, does accuracy improve?)*")
        a("- **Failure modes:** *(What types of questions fail most?)*")
        a("")

        # ── Appendix ──────────────────────────────────────────────────
        a("---")
        a("## Appendix — Run Configuration\n")
        a("```json")
        a(json.dumps(config, indent=2, default=str))
        a("```")

        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))

    # ------------------------------------------------------------------
    @staticmethod
    def _pct(val: Optional[float]) -> str:
        if val is None:
            return "N/A"
        return f"{val * 100:.1f}%"
