"""
Evaluation Engine
=================
Compares each model's generated SQL against:
  1. The gold SQL  (execution match + exact/partial SQL match)
  2. Other models' outputs  (pairwise agreement)

Metrics computed per (model × language):
  - Execution Accuracy (EX)        : model result values == gold result values (alias-insensitive)
  - Strict Exec Accuracy (Strict)  : model result rows + column aliases == gold
  - Valid SQL Rate (VR)            : fraction of questions that produced valid SQL
  - Exact Match (EM)               : generated SQL == gold SQL (sqlparse-normalised)
  - Partial Match (PM)             : weighted table + SQL clause overlap
  - Pairwise Agreement (PA)        : fraction of questions where this model's
                                     result matches at least one other model
  - Average Latency (s)

This follows evaluation conventions from:
  Spider (Yu et al., 2018), BIRD (Li et al., 2023), WikiSQL.
"""

from __future__ import annotations

import re
import logging
from decimal import Decimal
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import sqlparse

from packages.sql_query.query_executor import QueryExecutor
from .model_runner import ModelResult

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
def _normalise_sql(sql: str) -> str:
    """Use sqlparse to strip comments, standardise case/whitespace, and drop trailing semicolon."""
    cleaned = sqlparse.format(
        sql,
        strip_comments=True,
        keyword_case="lower",
        identifier_case="lower",
        strip_whitespace=True,
    )
    s = re.sub(r"\s+", " ", cleaned).strip().rstrip(";").strip()
    return s


def _normalise_value(val) -> str:
    """Normalise DB cell values (e.g. Decimal('100.00') == 100.0 == 100) for comparison."""
    if val is None:
        return "<NULL>"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float, Decimal)):
        try:
            d = Decimal(str(val)).normalize()
            # Avoid scientific notation like 1E+2 for 100
            txt = format(d, "f")
            if "." in txt:
                txt = txt.rstrip("0").rstrip(".")
            return txt
        except Exception:
            return str(val)
    return str(val).strip()


def _rows_equal(a: List[dict], b: List[dict], ignore_aliases: bool = True) -> bool:
    """
    Check if two result sets are equivalent.
    Order-insensitive across rows; normalises numeric/boolean/string values.
    When ignore_aliases=True (Spider/BIRD standard), column alias names are ignored.
    """
    def normalise_rows(rows):
        if ignore_aliases:
            return sorted(
                [tuple(sorted(_normalise_value(v) for v in row.values())) for row in rows]
            )
        return sorted(
            [tuple(sorted((k.lower(), _normalise_value(v)) for k, v in row.items())) for row in rows]
        )

    return normalise_rows(a) == normalise_rows(b)


def _extract_tables(sql: str) -> set:
    """Extract lowercase table names from SQL (FROM / JOIN clauses)."""
    patterns = [
        r'\bFROM\s+([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)?)',
        r'\bJOIN\s+([a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)?)',
    ]
    tables = set()
    for p in patterns:
        for match in re.findall(p, sql, re.IGNORECASE):
            tables.add(match.split(".")[-1].lower())
    return tables


_SQL_FEATURES = (
    "WHERE", "GROUP BY", "HAVING", "ORDER BY", "LIMIT",
    "DISTINCT", "COUNT", "SUM", "AVG", "MIN", "MAX",
)


def _extract_sql_features(sql: str) -> set:
    """Extract structural SQL clauses and aggregates present in a query."""
    upper = sql.upper()
    return {feat for feat in _SQL_FEATURES if re.search(r"\b" + feat.replace(" ", r"\s+") + r"\b", upper)}


def _partial_match(gen_sql: str, gold_sql: str) -> float:
    """
    Partial match score [0, 1].
    60% table overlap (FROM/JOIN) + 40% structural clause/aggregate overlap.
    """
    gold_tables = _extract_tables(gold_sql)
    gen_tables = _extract_tables(gen_sql)
    table_score = (len(gold_tables & gen_tables) / len(gold_tables)) if gold_tables else 1.0

    gold_feats = _extract_sql_features(gold_sql)
    gen_feats = _extract_sql_features(gen_sql)
    feat_score = (len(gold_feats & gen_feats) / len(gold_feats)) if gold_feats else 1.0

    return round(0.6 * table_score + 0.4 * feat_score, 3)


# ---------------------------------------------------------------------------
@dataclass
class EvaluationResult:
    """Evaluation of one ModelResult against gold SQL."""
    question_id:            str
    language:               str
    model_tag:              str
    model_name:             str

    # SQL quality
    is_valid_sql:           bool
    exact_match:            bool           # sqlparse-normalised SQL string match
    partial_match:          float          # weighted table + clause overlap [0, 1]

    # Execution quality
    gold_executed:          bool           # Could gold SQL be executed?
    model_executed:         bool           # Could model SQL be executed?
    execution_match:        Optional[bool] # Alias-insensitive value match (False if model invalid/failed)
    strict_execution_match: Optional[bool] = None  # Alias-sensitive row match
    execution_error:        Optional[str] = None   # PostgreSQL error if execution failed

    # Pairwise (filled in after all models run)
    pairwise_agree:         Optional[bool] = None  # Agrees with ≥1 other model?

    latency_seconds:        float = 0.0

    def as_dict(self) -> dict:
        return {
            "question_id":            self.question_id,
            "language":               self.language,
            "model_tag":              self.model_tag,
            "model_name":             self.model_name,
            "is_valid_sql":           self.is_valid_sql,
            "exact_match":            self.exact_match,
            "partial_match":          round(self.partial_match, 3),
            "gold_executed":          self.gold_executed,
            "model_executed":         self.model_executed,
            "execution_match":        self.execution_match,
            "strict_execution_match": self.strict_execution_match,
            "execution_error":        self.execution_error,
            "pairwise_agree":         self.pairwise_agree,
            "latency_seconds":        round(self.latency_seconds, 3),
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
        self._gold_cache: Dict[str, Optional[List[dict]]] = {}

    # ------------------------------------------------------------------
    def _execute(self, sql: str) -> Tuple[bool, Optional[List[dict]], Optional[str]]:
        """Execute SQL and return (success, rows, error)."""
        try:
            if not self.qe.connection:
                self.qe.connect()
            result = self.qe.execute_query(sql)
            if result["success"]:
                return True, result["rows"], None
            return False, None, result.get("error")
        except Exception as exc:
            logger.debug(f"Execution error: {exc}")
            return False, None, str(exc)

    # ------------------------------------------------------------------
    def _get_gold_rows(self, gold_sql: str) -> Tuple[bool, Optional[List[dict]]]:
        """Cache gold SQL execution results (avoid re-executing for every model)."""
        if gold_sql not in self._gold_cache:
            ok, rows, _ = self._execute(gold_sql)
            self._gold_cache[gold_sql] = rows if ok else None
        rows = self._gold_cache[gold_sql]
        return rows is not None, rows

    # ------------------------------------------------------------------
    def evaluate_one(
        self,
        model_result: ModelResult,
        gold_sql:     str,
    ) -> Tuple[EvaluationResult, Optional[List[dict]]]:
        """Evaluate a single ModelResult against gold SQL. Returns (EvaluationResult, model_rows)."""
        gold_ok, gold_rows = self._get_gold_rows(gold_sql)

        exact = False
        partial = 0.0
        model_executed = False
        model_rows: Optional[List[dict]] = None
        exec_error: Optional[str] = None

        # If gold SQL executed cleanly, any invalid/failing model query counts as False (0)
        exec_match: Optional[bool] = False if gold_ok else None
        strict_exec_match: Optional[bool] = False if gold_ok else None

        if model_result.generated_sql:
            exact = _normalise_sql(model_result.generated_sql) == _normalise_sql(gold_sql)
            partial = _partial_match(model_result.generated_sql, gold_sql)

            if model_result.is_valid_sql:
                model_ok, model_rows, exec_error = self._execute(model_result.generated_sql)
                model_executed = model_ok
                if gold_ok and model_ok and model_rows is not None:
                    exec_match = _rows_equal(gold_rows, model_rows, ignore_aliases=True)
                    strict_exec_match = _rows_equal(gold_rows, model_rows, ignore_aliases=False)

        er = EvaluationResult(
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
            strict_execution_match=strict_exec_match,
            execution_error=exec_error,
            latency_seconds=model_result.latency_seconds,
        )
        return er, model_rows

    # ------------------------------------------------------------------
    def evaluate_all(
        self,
        model_results:   List[ModelResult],
        questions_by_id: Dict[str, "BenchmarkQuestion"],  # noqa: F821
    ) -> List[EvaluationResult]:
        """
        Evaluate all model results against gold SQL and compute pairwise agreement
        without executing any model query twice.
        """
        from collections import defaultdict

        eval_results: List[EvaluationResult] = []
        model_rows_cache: Dict[Tuple[str, str, str], Optional[List[dict]]] = {}
        groups: Dict[Tuple[str, str], List[EvaluationResult]] = defaultdict(list)

        for mr in model_results:
            q = questions_by_id.get(mr.question_id)
            if not q:
                logger.warning(f"No question found for id {mr.question_id}")
                continue
            er, rows = self.evaluate_one(mr, q.gold_sql)
            eval_results.append(er)
            model_rows_cache[(mr.question_id, mr.language, mr.model_tag)] = rows
            groups[(er.question_id, er.language)].append(er)

        # Pairwise agreement (alias-insensitive) using cached rows
        for (qid, lang), group in groups.items():
            for er in group:
                my_rows = model_rows_cache.get((qid, lang, er.model_tag))
                if my_rows is None:
                    er.pairwise_agree = False
                    continue
                agree = False
                for other in group:
                    if other.model_tag == er.model_tag:
                        continue
                    other_rows = model_rows_cache.get((qid, lang, other.model_tag))
                    if other_rows is not None and _rows_equal(my_rows, other_rows, ignore_aliases=True):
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
        """
        from collections import defaultdict

        def empty_acc():
            return {
                "total": 0, "valid": 0, "exact": 0,
                "partial_sum": 0.0, "executed": 0,
                "exec_match": 0, "exec_match_total": 0,
                "strict_exec_match": 0, "strict_exec_total": 0,
                "pairwise_agree": 0, "pairwise_total": 0,
                "latency_sum": 0.0,
            }

        def add(acc, er: EvaluationResult):
            acc["total"]       += 1
            acc["valid"]       += int(er.is_valid_sql)
            acc["exact"]       += int(er.exact_match)
            acc["partial_sum"] += er.partial_match
            acc["executed"]    += int(er.model_executed)
            acc["latency_sum"] += er.latency_seconds
            if er.execution_match is not None:
                acc["exec_match_total"] += 1
                acc["exec_match"]       += int(er.execution_match)
            if er.strict_execution_match is not None:
                acc["strict_exec_total"] += 1
                acc["strict_exec_match"] += int(er.strict_execution_match)
            if er.pairwise_agree is not None:
                acc["pairwise_total"] += 1
                acc["pairwise_agree"] += int(er.pairwise_agree)

        def finalise(acc) -> dict:
            n = acc["total"] or 1
            em_n = acc["exec_match_total"] or 1
            st_n = acc["strict_exec_total"] or 1
            pw_n = acc["pairwise_total"] or 1
            return {
                "total_questions":           acc["total"],
                "valid_sql_rate":            round(acc["valid"]     / n,    3),
                "exact_match_rate":          round(acc["exact"]     / n,    3),
                "partial_match_avg":         round(acc["partial_sum"]/ n,   3),
                "execution_rate":            round(acc["executed"]   / n,   3),
                "execution_accuracy":        round(acc["exec_match"] / em_n,3) if acc["exec_match_total"] else None,
                "strict_execution_accuracy": round(acc["strict_exec_match"] / st_n, 3) if acc["strict_exec_total"] else None,
                "pairwise_agreement":        round(acc["pairwise_agree"] / pw_n, 3) if acc["pairwise_total"] else None,
                "avg_latency_s":             round(acc["latency_sum"]   / n, 3),
            }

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
