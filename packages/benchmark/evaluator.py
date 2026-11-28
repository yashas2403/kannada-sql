"""
Evaluation Engine
=================
Compares each model's generated SQL against:
  1. The gold SQL  (execution match + exact/partial SQL match)
  2. Other models' outputs  (pairwise agreement)

Metrics computed per (model × language):
  - Execution Accuracy (EX)  : model result rows == gold result rows
  - Valid SQL Rate (VR)       : fraction of questions that produced valid SQL
  - Exact Match (EM)          : generated SQL == gold SQL (normalised)
  - Partial Match (PM)        : subset of gold tables/columns present
  - Pairwise Agreement (PA)   : fraction of questions where this model's
                                 result matches at least one other model
  - Average Latency (ms)
  - Validity Rate

This follows evaluation conventions from:
  Spider (Yu et al., 2018), BIRD (Li et al., 2023), WikiSQL.
"""

from __future__ import annotations

import re
import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from packages.sql_query.query_executor import QueryExecutor
from .model_runner import ModelResult

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
def _normalise_sql(sql: str) -> str:
    """Lowercase, collapse whitespace, strip trailing semicolon."""
    s = sql.lower().strip().rstrip(";")
    s = re.sub(r"\s+", " ", s)
    return s


def _rows_equal(a: List[dict], b: List[dict]) -> bool:
    """
    Check if two result sets are equivalent.
    Order-insensitive; converts all values to strings for comparison.
    """
    def normalise_rows(rows):
        return sorted(
            [tuple(sorted((k, str(v)) for k, v in row.items())) for row in rows]
        )
    return normalise_rows(a) == normalise_rows(b)


def _extract_tables(sql: str) -> set:
    """Extract table names from SQL (FROM / JOIN clauses)."""
    patterns = [r'\bFROM\s+(\w+)', r'\bJOIN\s+(\w+)']
    tables = set()
    for p in patterns:
        tables.update(re.findall(p, sql, re.IGNORECASE))
    return tables


def _partial_match(gen_sql: str, gold_sql: str) -> float:
    """
    Partial match score [0, 1].
    Currently: fraction of gold tables that appear in generated SQL.
    """
    gold_tables = _extract_tables(gold_sql)
    if not gold_tables:
        return 1.0
    gen_tables  = _extract_tables(gen_sql)
    matched = gold_tables & gen_tables
    return len(matched) / len(gold_tables)


# ---------------------------------------------------------------------------
@dataclass
class EvaluationResult:
    """Evaluation of one ModelResult against gold SQL."""
    question_id:      str
    language:         str
    model_tag:        str
    model_name:       str

    # SQL quality
    is_valid_sql:     bool
    exact_match:      bool           # normalised SQL string match
    partial_match:    float          # table overlap score [0, 1]

    # Execution quality (None if SQL was invalid or execution failed)
    gold_executed:    bool           # Could gold SQL be executed?
    model_executed:   bool           # Could model SQL be executed?
    execution_match:  Optional[bool] # Result rows equal?

    # Pairwise (filled in after all models run)
    pairwise_agree:   Optional[bool] = None  # Agrees with ≥1 other model?

    latency_seconds:  float = 0.0

    def as_dict(self) -> dict:
        return {
            "question_id":    self.question_id,
            "language":       self.language,
            "model_tag":      self.model_tag,
            "model_name":     self.model_name,
            "is_valid_sql":   self.is_valid_sql,
            "exact_match":    self.exact_match,
            "partial_match":  round(self.partial_match, 3),
            "gold_executed":  self.gold_executed,
            "model_executed": self.model_executed,
            "execution_match": self.execution_match,
            "pairwise_agree": self.pairwise_agree,
            "latency_seconds": round(self.latency_seconds, 3),
        }


class Evaluator:
    """
    Evaluates a list of ModelResults against gold SQL using PostgreSQL execution.

    Usage
    -----
    evaluator = Evaluator(query_executor)
    eval_results = evaluator.evaluate_all(model_results, benchmark_questions)
    summary = evaluator.compute_summary(eval_results)
    """

    def __init__(self, query_executor: QueryExecutor):
        self.qe = query_executor
        self._gold_cache: Dict[str, Optional[List[dict]]] = {}  # gold_sql → rows

    # ------------------------------------------------------------------
    def _execute(self, sql: str) -> Tuple[bool, Optional[List[dict]]]:
        """Execute SQL and return (success, rows). Returns (False, None) on error."""
        try:
            if not self.qe.connection:
                self.qe.connect()
            result = self.qe.execute_query(sql)
            if result["success"]:
                return True, result["rows"]
            return False, None
        except Exception as exc:
            logger.debug(f"Execution error: {exc}")
            return False, None

    # ------------------------------------------------------------------
    def _get_gold_rows(self, gold_sql: str) -> Tuple[bool, Optional[List[dict]]]:
        """Cache gold SQL execution results (avoid re-executing for every model)."""
        if gold_sql not in self._gold_cache:
            ok, rows = self._execute(gold_sql)
            self._gold_cache[gold_sql] = rows if ok else None
        rows = self._gold_cache[gold_sql]
        return rows is not None, rows

    # ------------------------------------------------------------------
    def evaluate_one(
        self,
        model_result: ModelResult,
        gold_sql:     str,
    ) -> EvaluationResult:
        """Evaluate a single ModelResult against the gold SQL."""

        gold_ok, gold_rows = self._get_gold_rows(gold_sql)

        # Exact match (normalised)
        exact = False
        partial = 0.0
        exec_match: Optional[bool] = None
        model_executed = False

        if model_result.generated_sql:
            exact   = _normalise_sql(model_result.generated_sql) == _normalise_sql(gold_sql)
            partial = _partial_match(model_result.generated_sql, gold_sql)

            if model_result.is_valid_sql:
                model_ok, model_rows = self._execute(model_result.generated_sql)
                model_executed = model_ok
                if gold_ok and model_ok:
                    exec_match = _rows_equal(gold_rows, model_rows)
                elif model_ok:
                    exec_match = None   # gold failed — can't compare

        return EvaluationResult(
            question_id=model_result.question_id,
            language=model_result.language,
            model_tag=model_result.model_tag,
            model_name=model_result.model_name,
            is_valid_sql=model_result.is_valid_sql,
            exact_match=exact,
            partial_match=partial,
            gold_executed=gold_ok,
            model_executed=model_executed,
            execution_match=exec_match,
            latency_seconds=model_result.latency_seconds,
        )

    # ------------------------------------------------------------------
    def evaluate_all(
        self,
        model_results:       List[ModelResult],
        questions_by_id:     Dict[str, "BenchmarkQuestion"],  # noqa: F821
    ) -> List[EvaluationResult]:
        """
        Evaluate all model results.
        Also computes pairwise agreement across models for each (question, language).
        """
        eval_results: List[EvaluationResult] = []

        for mr in model_results:
            q = questions_by_id.get(mr.question_id)
            if not q:
                logger.warning(f"No question found for id {mr.question_id}")
                continue
            er = self.evaluate_one(mr, q.gold_sql)
            eval_results.append(er)

        # ── Pairwise agreement ────────────────────────────────────────
        # Group by (question_id, language), then check if model's execution
        # result matches at least one other model's execution result.
        from collections import defaultdict
        groups: Dict[Tuple[str, str], List[EvaluationResult]] = defaultdict(list)
        for er in eval_results:
            groups[(er.question_id, er.language)].append(er)

        # Cache model→rows for pairwise comparison
        model_rows_cache: Dict[Tuple[str, str, str], Optional[List[dict]]] = {}

        for mr in model_results:
            key = (mr.question_id, mr.language, mr.model_tag)
            if mr.generated_sql and mr.is_valid_sql:
                _, rows = self._execute(mr.generated_sql)
                model_rows_cache[key] = rows
            else:
                model_rows_cache[key] = None

        for (qid, lang), group in groups.items():
            for er in group:
                my_rows = model_rows_cache.get((qid, lang, er.model_tag))
                if my_rows is None:
                    er.pairwise_agree = False
                    continue
                # Compare against every other model in this group
                agree = False
                for other in group:
                    if other.model_tag == er.model_tag:
                        continue
                    other_rows = model_rows_cache.get((qid, lang, other.model_tag))
                    if other_rows is not None and _rows_equal(my_rows, other_rows):
                        agree = True
                        break
                er.pairwise_agree = agree

        return eval_results

    # ------------------------------------------------------------------
    def compute_summary(
        self,
        eval_results: List[EvaluationResult],
    ) -> Dict:
        """
        Aggregate metrics per (model, language) and overall.

        Returns a nested dict:
          {
            "by_model_language": { "model_tag": { "language": {metrics} } },
            "by_model":          { "model_tag": {metrics} },
            "by_language":       { "language":  {metrics} },
            "overall":           {metrics},
          }
        """
        from collections import defaultdict

        def empty_acc():
            return {
                "total": 0, "valid": 0, "exact": 0,
                "partial_sum": 0.0, "executed": 0,
                "exec_match": 0, "exec_match_total": 0,
                "pairwise_agree": 0, "pairwise_total": 0,
                "latency_sum": 0.0,
            }

        def add(acc, er: EvaluationResult):
            acc["total"]        += 1
            acc["valid"]        += int(er.is_valid_sql)
            acc["exact"]        += int(er.exact_match)
            acc["partial_sum"]  += er.partial_match
            acc["executed"]     += int(er.model_executed)
            acc["latency_sum"]  += er.latency_seconds
            if er.execution_match is not None:
                acc["exec_match_total"] += 1
                acc["exec_match"]       += int(er.execution_match)
            if er.pairwise_agree is not None:
                acc["pairwise_total"] += 1
                acc["pairwise_agree"] += int(er.pairwise_agree)

        def finalise(acc) -> dict:
            n = acc["total"] or 1
            em_n = acc["exec_match_total"] or 1
            pw_n = acc["pairwise_total"] or 1
            return {
                "total_questions":    acc["total"],
                "valid_sql_rate":     round(acc["valid"]     / n,    3),
                "exact_match_rate":   round(acc["exact"]     / n,    3),
                "partial_match_avg":  round(acc["partial_sum"]/ n,   3),
                "execution_rate":     round(acc["executed"]   / n,   3),
                "execution_accuracy": round(acc["exec_match"] / em_n,3) if acc["exec_match_total"] else None,
                "pairwise_agreement": round(acc["pairwise_agree"]/pw_n,3) if acc["pairwise_total"] else None,
                "avg_latency_s":      round(acc["latency_sum"]   / n, 3),
            }

        # Accumulators
        by_ml:   Dict[str, Dict[str, dict]] = defaultdict(lambda: defaultdict(empty_acc))
        by_m:    Dict[str, dict]            = defaultdict(empty_acc)
        by_l:    Dict[str, dict]            = defaultdict(empty_acc)
        overall                             = empty_acc()

        for er in eval_results:
            add(by_ml[er.model_tag][er.language], er)
            add(by_m[er.model_tag], er)
            add(by_l[er.language], er)
            add(overall, er)

        return {
            "by_model_language": {
                m: {l: finalise(a) for l, a in langs.items()}
                for m, langs in by_ml.items()
            },
            "by_model":    {m: finalise(a) for m, a in by_m.items()},
            "by_language": {l: finalise(a) for l, a in by_l.items()},
            "overall":     finalise(overall),
        }
