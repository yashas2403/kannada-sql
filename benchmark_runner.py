#!/usr/bin/env python3
"""
benchmark_runner.py — Main entry point for the multi-model NL→SQL benchmark.

Usage
-----
# Full benchmark run (all configured models × all 3 languages):
  python benchmark_runner.py

# Subset — only easy questions, only English + Kanglish:
  python benchmark_runner.py --difficulty easy --languages english kanglish

# Specific models:
  python benchmark_runner.py --models qwen2.5-coder:7b deepseek-coder:6.7b

# Check which models are available in Ollama:
  python benchmark_runner.py --check-models

# Generate sample dataset scaffold (then fill in gold_sql manually):
  python benchmark_runner.py --create-sample

# Export dataset to CSV for annotation in Excel / Google Sheets:
  python benchmark_runner.py --export-csv benchmark/data/questions_export.csv

# Import annotated CSV back to JSON:
  python benchmark_runner.py --import-csv benchmark/data/questions_export.csv

Flow
----
1. Load benchmark questions  (benchmark/data/questions.json)
2. Build schema context       (from live PostgreSQL — same DB as the app)
3. For each question × language × model: infer SQL, validate, execute
4. Evaluate against gold SQL  (execution match, exact/partial SQL match, pairwise)
5. Generate report            (benchmark/results/run_<ts>/{report.md, results.csv, ...})
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import logging
from collections import defaultdict
from pathlib import Path

# ── Make sure project root is on the path ────────────────────────────
sys.path.insert(0, str(Path(__file__).parent))

from config import Config
from packages.sql_query.schema_analyzer import SchemaAnalyzer
from packages.sql_query.query_executor  import QueryExecutor
from packages.benchmark import (
    BenchmarkDataset, ModelRunner, Evaluator, ReportGenerator,
)
from packages.benchmark.model_runner import MODEL_CATALOGUE

# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s  %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Default benchmark configuration
# Edit these or override via CLI flags.
# ---------------------------------------------------------------------------
DEFAULT_MODELS = [
    "qwen2.5-coder:7b",        # Qwen — best overall NL→SQL accuracy at 7B
    "deepseek-coder:6.7b",     # DeepSeek — strong SQL specialist
    "gemma3:9b",               # Gemma — Google's OSS model
    "llama3.1:8b",             # Llama 3.1 — GPT-OSS representative
    "sqlcoder:7b",             # SQLCoder — Defog SQL specialist
]

DEFAULT_LANGUAGES = ["english", "kanglish", "kannada"]

DATASET_PATH    = Path("benchmark/data/questions.json")
RESULTS_DIR     = Path("benchmark/results")
SAMPLE_SIZE     = 10   # number of sample questions created by --create-sample


# ===========================================================================
# Helpers
# ===========================================================================

def _build_schema(cfg: Config) -> str:
    """Connect to PostgreSQL and generate a schema description string."""
    sa = SchemaAnalyzer(
        host=cfg.POSTGRES_HOST, port=cfg.POSTGRES_PORT,
        database=cfg.POSTGRES_DB, user=cfg.POSTGRES_USER,
        password=cfg.POSTGRES_PASSWORD,
    )
    sa.connect()
    desc = sa.generate_schema_description()
    sa.disconnect()
    return desc


def _build_executor(cfg: Config) -> QueryExecutor:
    qe = QueryExecutor(
        host=cfg.POSTGRES_HOST, port=cfg.POSTGRES_PORT,
        database=cfg.POSTGRES_DB, user=cfg.POSTGRES_USER,
        password=cfg.POSTGRES_PASSWORD,
        timeout=cfg.SQL_QUERY_TIMEOUT,
        max_rows=cfg.SQL_MAX_ROWS,
    )
    qe.connect()
    return qe


def _create_sample_dataset(path: Path, n: int = SAMPLE_SIZE) -> None:
    """
    Create a minimal sample benchmark JSON file.
    Gold SQL values are PLACEHOLDERS — replace them with real queries
    before running the benchmark.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    samples = []
    templates = [
        {
            "domain": "NAV",
            "english":  "Show top {k} schemes by latest NAV value",
            "kanglish": "Top {k} schemes NAV highest enu show madi",
            "kannada":  "ಅತ್ಯಧಿಕ NAV ಮೌಲ್ಯದ {k} ಯೋಜನೆಗಳನ್ನು ತೋರಿಸಿ",
            "gold_sql": "SELECT s.scheme_name, n.nav_value FROM schemes s JOIN nav_history n ON s.id = n.scheme_id ORDER BY n.nav_value DESC LIMIT {k};",
            "difficulty": "easy",
        },
        {
            "domain": "AUM",
            "english":  "List all equity schemes with AUM greater than 1000 crore",
            "kanglish": "Equity schemes AUM 1000 crore ge hechchu iru list madi",
            "kannada":  "1000 ಕೋಟಿಗಿಂತ ಹೆಚ್ಚು AUM ಇರುವ ಇಕ್ವಿಟಿ ಯೋಜನೆಗಳು",
            "gold_sql": "SELECT scheme_name, aum FROM v_scheme_aum WHERE category = 'Equity' AND aum > 1000 LIMIT 20;",
            "difficulty": "easy",
        },
        {
            "domain": "SIP",
            "english":  "Show all active SIP mandates due this month",
            "kanglish": "This month due aagiruva active SIP mandates show madi",
            "kannada":  "ಈ ತಿಂಗಳು ಡ್ಯೂ ಆಗುವ ಸಕ್ರಿಯ SIP ಮ್ಯಾಂಡೇಟ್‌ಗಳು",
            "gold_sql": "SELECT * FROM mandates WHERE mandate_type = 'SIP' AND status = 'active' AND EXTRACT(MONTH FROM next_debit_date) = EXTRACT(MONTH FROM CURRENT_DATE) LIMIT 20;",
            "difficulty": "medium",
        },
        {
            "domain": "Investor",
            "english":  "What is the total portfolio value for investor with PAN ABCDE1234F?",
            "kanglish": "PAN ABCDE1234F investor portfolio value total enu?",
            "kannada":  "PAN ABCDE1234F ಹೊಂದಿರುವ ಹೂಡಿಕೆದಾರರ ಒಟ್ಟು ಪೋರ್ಟ್ಫೋಲಿಯೊ ಮೌಲ್ಯ ಎಷ್ಟು?",
            "gold_sql": "SELECT i.pan, SUM(h.current_value) AS total_value FROM investors i JOIN folios f ON i.id = f.investor_id JOIN holdings h ON f.id = h.folio_id WHERE i.pan = 'ABCDE1234F' GROUP BY i.pan LIMIT 20;",
            "difficulty": "medium",
        },
        {
            "domain": "NAV",
            "english":  "Which schemes had negative NAV movement in the last 30 days?",
            "kanglish": "Last 30 days li NAV negative agi move aada schemes yavu?",
            "kannada":  "ಕಳೆದ 30 ದಿನಗಳಲ್ಲಿ ನಕಾರಾತ್ಮಕ NAV ಚಲನೆ ಇದ್ದ ಯೋಜನೆಗಳು ಯಾವುವು?",
            "gold_sql": "SELECT s.scheme_name, n.nav_value, n.nav_date FROM schemes s JOIN nav_history n ON s.id = n.scheme_id WHERE n.nav_date >= CURRENT_DATE - INTERVAL '30 days' AND n.nav_value < LAG(n.nav_value) OVER (PARTITION BY n.scheme_id ORDER BY n.nav_date) LIMIT 20;",
            "difficulty": "hard",
        },
        {
            "domain": "Returns",
            "english":  "Show XIRR for all folios of investor ABCDE1234F",
            "kanglish": "Investor ABCDE1234F ra ella folios XIRR show madi",
            "kannada":  "ABCDE1234F ಹೂಡಿಕೆದಾರರ ಎಲ್ಲಾ ಫೋಲಿಯೊಗಳ XIRR ತೋರಿಸಿ",
            "gold_sql": "SELECT f.folio_number, h.xirr FROM folios f JOIN holdings h ON f.id = h.folio_id JOIN investors i ON f.investor_id = i.id WHERE i.pan = 'ABCDE1234F' LIMIT 20;",
            "difficulty": "medium",
        },
        {
            "domain": "Transactions",
            "english":  "List all redemption transactions in the last 7 days",
            "kanglish": "Last 7 days li aaada ella redemption transactions list madi",
            "kannada":  "ಕಳೆದ 7 ದಿನಗಳಲ್ಲಿ ನಡೆದ ಎಲ್ಲಾ ರಿಡೆಂಪ್ಷನ್ ವ್ಯವಹಾರಗಳು",
            "gold_sql": "SELECT * FROM transactions WHERE transaction_type = 'Redemption' AND transaction_date >= CURRENT_DATE - INTERVAL '7 days' LIMIT 20;",
            "difficulty": "easy",
        },
        {
            "domain": "FundHouse",
            "english":  "Show total AUM per fund house sorted by highest AUM",
            "kanglish": "Fund house prati total AUM highest ninda sort madi show madi",
            "kannada":  "ಪ್ರತಿ ಫಂಡ್ ಹೌಸ್‌ನ ಒಟ್ಟು AUM ಅನ್ನು ಹೆಚ್ಚಿನಿಂದ ಕಡಿಮೆಗೆ ತೋರಿಸಿ",
            "gold_sql": "SELECT fh.name, SUM(va.aum) AS total_aum FROM fund_houses fh JOIN schemes s ON s.fund_house_id = fh.id JOIN v_scheme_aum va ON va.scheme_id = s.id GROUP BY fh.name ORDER BY total_aum DESC LIMIT 20;",
            "difficulty": "medium",
        },
        {
            "domain": "NAV",
            "english":  "What was the NAV of scheme 'HDFC Top 100' on 2024-01-15?",
            "kanglish": "'HDFC Top 100' scheme NAV 2024-01-15 date li enu itu?",
            "kannada":  "'HDFC Top 100' ಯೋಜನೆಯ 2024-01-15 ದಿನದ NAV ಏನು?",
            "gold_sql": "SELECT s.scheme_name, n.nav_value, n.nav_date FROM schemes s JOIN nav_history n ON s.id = n.scheme_id WHERE s.scheme_name ILIKE '%HDFC Top 100%' AND n.nav_date = '2024-01-15' LIMIT 20;",
            "difficulty": "easy",
        },
        {
            "domain": "Investor",
            "english":  "How many investors have completed KYC?",
            "kanglish": "Yeshtu investors KYC complete maadidraru?",
            "kannada":  "ಎಷ್ಟು ಹೂಡಿಕೆದಾರರು KYC ಪೂರ್ಣಗೊಳಿಸಿದ್ದಾರೆ?",
            "gold_sql": "SELECT COUNT(*) AS kyc_completed FROM investors WHERE kyc_status = 'verified' LIMIT 20;",
            "difficulty": "easy",
        },
    ]

    for i, t in enumerate(templates[:n]):
        samples.append({
            "id":         f"Q{i+1:03d}",
            "domain":     t["domain"],
            "difficulty": t["difficulty"],
            "english":    t["english"].format(k=10),
            "kanglish":   t["kanglish"].format(k=10),
            "kannada":    t["kannada"].format(k=10),
            "gold_sql":   t["gold_sql"].format(k=10),
            "notes":      "Sample — verify gold_sql against your actual schema before benchmarking",
        })

    with open(path, "w", encoding="utf-8") as f:
        json.dump(samples, f, ensure_ascii=False, indent=2)

    print(f"✓ Sample dataset created → {path}")
    print(f"  {n} questions across domains: NAV, AUM, SIP, Investor, Transactions, FundHouse")
    print(f"\n  ⚠️  IMPORTANT: Verify / update gold_sql in {path}")
    print(f"      Run: python benchmark_runner.py --export-csv benchmark/data/sample.csv")
    print(f"      Then fill in gold_sql in the CSV and import back.")


# ===========================================================================
# Main
# ===========================================================================

def parse_args():
    p = argparse.ArgumentParser(
        description="Multi-model NL→SQL benchmark for Kannada/Kanglish/English"
    )
    p.add_argument("--models",      nargs="+", default=DEFAULT_MODELS,
                   help="Ollama model tags to benchmark")
    p.add_argument("--languages",   nargs="+", default=DEFAULT_LANGUAGES,
                   choices=["english", "kanglish", "kannada"],
                   help="Languages to test")
    p.add_argument("--difficulty",  choices=["easy", "medium", "hard"],
                   help="Only run questions of this difficulty")
    p.add_argument("--domain",      help="Only run questions in this domain")
    p.add_argument("--ids",         nargs="+", help="Specific question IDs to run")
    p.add_argument("--dataset",     default=str(DATASET_PATH),
                   help="Path to benchmark JSON dataset")
    p.add_argument("--results-dir", default=str(RESULTS_DIR),
                   help="Directory to save results")
    p.add_argument("--ollama-url",  default="http://localhost:11434")
    p.add_argument("--check-models",action="store_true",
                   help="Check which models are available in Ollama and exit")
    p.add_argument("--create-sample", action="store_true",
                   help=f"Create a {SAMPLE_SIZE}-question sample dataset and exit")
    p.add_argument("--export-csv",  metavar="PATH",
                   help="Export dataset to CSV for annotation and exit")
    p.add_argument("--import-csv",  metavar="PATH",
                   help="Import annotated CSV back to JSON and exit")
    p.add_argument("--dry-run",     action="store_true",
                   help="Load dataset and print plan without running inference")
    return p.parse_args()


def main():
    args = parse_args()

    # ── Utility modes ────────────────────────────────────────────────
    if args.create_sample:
        _create_sample_dataset(Path(args.dataset))
        return

    if args.export_csv:
        ds = BenchmarkDataset(args.dataset)
        ds.to_csv(args.export_csv)
        return

    if args.import_csv:
        BenchmarkDataset.from_csv(args.import_csv, args.dataset)
        return

    if args.check_models:
        print("\n📡 Checking model availability in Ollama...\n")
        runner = ModelRunner(
            models=args.models,
            schema_description="",
            ollama_base_url=args.ollama_url,
        )
        avail = runner.check_models_available()
        for tag, ok in avail.items():
            meta = MODEL_CATALOGUE.get(tag, {})
            name = meta.get("display_name", tag)
            status = "✅ available" if ok else "❌ NOT FOUND — run: ollama pull " + tag
            print(f"  {name:<35} {status}")
        return

    # ── Main benchmark run ──────────────────────────────────────────
    print("\n" + "="*65)
    print("  Multi-Model NL→SQL Benchmark")
    print(f"  Models   : {len(args.models)} — {', '.join(args.models)}")
    print(f"  Languages: {', '.join(args.languages)}")
    print("="*65 + "\n")

    # 1. Load dataset
    logger.info("Loading benchmark dataset...")
    ds = BenchmarkDataset(args.dataset)
    questions = ds.filter(
        difficulty=args.difficulty,
        domain=args.domain,
        ids=args.ids,
    )
    if not questions:
        print("❌ No questions match the filters. Exiting.")
        return

    total_runs = len(questions) * len(args.languages) * len(args.models)
    print(f"📋 Questions  : {len(questions)} (filtered from {len(ds)} total)")
    print(f"🌐 Languages  : {', '.join(args.languages)}")
    print(f"🤖 Models     : {len(args.models)}")
    print(f"⚡ Total runs : {total_runs}\n")

    if args.dry_run:
        print("🏃 DRY RUN — no inference will be executed.")
        print("\nDataset stats:", json.dumps(ds.stats(), indent=2))
        return

    # 2. Build schema context
    logger.info("Connecting to PostgreSQL and building schema context...")
    try:
        schema_desc = _build_schema(Config)
        print(f"✓ Schema loaded ({len(schema_desc)} chars)\n")
    except Exception as exc:
        print(f"❌ Could not connect to PostgreSQL: {exc}")
        print("   Make sure your .env is configured and PostgreSQL is running.")
        sys.exit(1)

    # 3. Build executor for evaluation
    logger.info("Setting up query executor...")
    try:
        qe = _build_executor(Config)
    except Exception as exc:
        print(f"❌ Query executor failed: {exc}")
        sys.exit(1)

    # 4. Build runner
    runner = ModelRunner(
        models=args.models,
        schema_description=schema_desc,
        ollama_base_url=args.ollama_url,
    )

    # 5. Run all (question × language × model)
    print("─"*65)
    print("  Running inference...\n")
    t_start = time.time()
    all_model_results = []

    for i, q in enumerate(questions, 1):
        print(f"\n[{i}/{len(questions)}] Q{q.id} — {q.english[:60]}")
        results = runner.run_question(q, languages=args.languages)
        all_model_results.extend(results)

    inference_time = round(time.time() - t_start, 1)
    valid_count = sum(1 for r in all_model_results if r.is_valid_sql)
    print(f"\n✓ Inference complete — {inference_time}s total")
    print(f"  Valid SQL: {valid_count}/{len(all_model_results)} ({100*valid_count//len(all_model_results)}%)\n")

    # 6. Evaluate
    print("─"*65)
    print("  Evaluating results...\n")
    questions_by_id = {q.id: q for q in questions}
    evaluator = Evaluator(qe)
    eval_results = evaluator.evaluate_all(all_model_results, questions_by_id)
    summary     = evaluator.compute_summary(eval_results)

    # 7. Report
    print("─"*65)
    print("  Generating report...\n")
    rg = ReportGenerator(output_dir=args.results_dir)
    config = {
        "models":          args.models,
        "languages":       args.languages,
        "questions_total": len(questions),
        "difficulty":      args.difficulty,
        "domain":          args.domain,
        "ollama_url":      args.ollama_url,
        "inference_time_s": inference_time,
        "total_runs":      total_runs,
    }
    run_dir = rg.save_run(all_model_results, eval_results, summary, config)

    # 8. Print quick summary to console
    print("\n" + "="*65)
    print("  QUICK RESULTS SUMMARY")
    print("="*65)
    by_model = summary.get("by_model", {})
    print(f"\n{'Model':<35} {'Valid SQL':>9} {'Exec Acc':>9} {'Avg Lat':>8}")
    print("-"*65)
    for tag, m in sorted(by_model.items(), key=lambda x: -(x[1].get("execution_accuracy") or 0)):
        meta = MODEL_CATALOGUE.get(tag, {})
        name = meta.get("display_name", tag)
        ex_acc = m.get("execution_accuracy")
        ex_str = f"{ex_acc*100:.1f}%" if ex_acc is not None else "N/A"
        print(
            f"{name:<35} "
            f"{m.get('valid_sql_rate', 0)*100:>8.1f}% "
            f"{ex_str:>9} "
            f"{m.get('avg_latency_s', 0):>7.1f}s"
        )
    print("="*65)
    print(f"\nFull report → {run_dir / 'report.md'}")
    print(f"CSV data   → {run_dir / 'results.csv'}\n")

    qe.disconnect()


if __name__ == "__main__":
    main()
