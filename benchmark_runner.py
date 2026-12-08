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
from packages.benchmark.model_runner import MODEL_CATALOGUE, ModelResult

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
    "gemma3:12b",              # Gemma — Google's OSS model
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

def _build_schema(cfg: Config):
    """Connect to PostgreSQL, populate SchemaAnalyzer cache, and return (sa, desc)."""
    sa = SchemaAnalyzer(
        host=cfg.POSTGRES_HOST, port=cfg.POSTGRES_PORT,
        database=cfg.POSTGRES_DB, user=cfg.POSTGRES_USER,
        password=cfg.POSTGRES_PASSWORD,
    )
    sa.connect()
    desc = sa.generate_schema_description()
    sa.disconnect()
    return sa, desc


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
            "domain": "Film",
            "english":  "How many films are there for each rating?",
            "kanglish": "Prati rating ge eshtu films ive count madi",
            "kannada":  "ಪ್ರತಿ ರೇಟಿಂಗ್‌ಗೆ ಎಷ್ಟು ಚಲನಚಿತ್ರಗಳಿವೆ?",
            "gold_sql": "SELECT f.rating, COUNT(*) AS film_count FROM film f GROUP BY f.rating ORDER BY film_count DESC LIMIT 20;",
            "difficulty": "easy",
        },
        {
            "domain": "Category",
            "english":  "Show the number of films in each category sorted by highest count",
            "kanglish": "Prati category li eshtu films ive highest count prakaara sort madi show madi",
            "kannada":  "ಪ್ರತಿ ವರ್ಗದಲ್ಲಿರುವ ಚಲನಚಿತ್ರಗಳ ಸಂಖ್ಯೆಯನ್ನು ಹೆಚ್ಚಿನಿಂದ ಕಡಿಮೆಗೆ ತೋರಿಸಿ",
            "gold_sql": "SELECT c.name AS category_name, COUNT(fc.film_id) AS film_count FROM category c JOIN film_category fc ON c.category_id = fc.category_id GROUP BY c.name ORDER BY film_count DESC LIMIT 20;",
            "difficulty": "easy",
        },
        {
            "domain": "Customer",
            "english":  "How many active customers are there?",
            "kanglish": "Eshtu active customers iddare count madi",
            "kannada":  "ಎಷ್ಟು ಸಕ್ರಿಯ ಗ್ರಾಹಕರಿದ್ದಾರೆ?",
            "gold_sql": "SELECT COUNT(*) AS active_customers FROM customer c WHERE c.active = 1 LIMIT 20;",
            "difficulty": "easy",
        },
        {
            "domain": "Film",
            "english":  "List the title and length of all G-rated films shorter than 50 minutes",
            "kanglish": "50 minutes ginta kadime length iruva G rating films title mattu length list madi",
            "kannada":  "50 ನಿಮಿಷಗಳಿಗಿಂತ ಕಡಿಮೆ ಅವಧಿಯ G ರೇಟಿಂಗ್ ಚಲನಚಿತ್ರಗಳ ಶೀರ್ಷಿಕೆ ಮತ್ತು ಅವಧಿಯನ್ನು ಪಟ್ಟಿ ಮಾಡಿ",
            "gold_sql": "SELECT f.title, f.length FROM film f WHERE f.rating = 'G' AND f.length < 50 ORDER BY f.title ASC LIMIT 20;",
            "difficulty": "easy",
        },
        {
            "domain": "Rental",
            "english":  "How many rentals have not been returned yet?",
            "kanglish": "Innu return aagada rentals eshtu ive?",
            "kannada":  "ಇನ್ನೂ ಹಿಂತಿರುಗಿಸದ ಬಾಡಿಗೆಗಳು ಎಷ್ಟು ಇವೆ?",
            "gold_sql": "SELECT COUNT(*) AS unreturned_rentals FROM rental r WHERE r.return_date IS NULL LIMIT 20;",
            "difficulty": "easy",
        },
        {
            "domain": "Payment",
            "english":  "Show the first name, last name, and total payment amount collected by each staff member",
            "kanglish": "Prati staff member first name, last name mattu collect maadida total payment amount eshtu show madi",
            "kannada":  "ಪ್ರತಿ ಸಿಬ್ಬಂದಿಯ ಮೊದಲ ಹೆಸರು, ಕೊನೆಯ ಹೆಸರು ಮತ್ತು ಸಂಗ್ರಹಿಸಿದ ಒಟ್ಟು ಪಾವತಿ ಮೊತ್ತವನ್ನು ತೋರಿಸಿ",
            "gold_sql": "SELECT s.first_name, s.last_name, SUM(p.amount) AS total_amount FROM staff s JOIN payment p ON s.staff_id = p.staff_id GROUP BY s.staff_id, s.first_name, s.last_name ORDER BY total_amount DESC LIMIT 20;",
            "difficulty": "medium",
        },
        {
            "domain": "Customer",
            "english":  "Show the first name, last name, and total payment amount of the top {k} customers",
            "kanglish": "Total payment amount prakaara top {k} customers first name, last name mattu total amount show madi",
            "kannada":  "ಒಟ್ಟು ಪಾವತಿ ಮೊತ್ತದ ಪ್ರಕಾರ ಟಾಪ್ {k} ಗ್ರಾಹಕರ ಮೊದಲ ಹೆಸರು, ಕೊನೆಯ ಹೆಸರು ಮತ್ತು ಒಟ್ಟು ಮೊತ್ತವನ್ನು ತೋರಿಸಿ",
            "gold_sql": "SELECT c.first_name, c.last_name, SUM(p.amount) AS total_paid FROM customer c JOIN payment p ON c.customer_id = p.customer_id GROUP BY c.customer_id, c.first_name, c.last_name ORDER BY total_paid DESC LIMIT {k};",
            "difficulty": "medium",
        },
        {
            "domain": "Actor",
            "english":  "List the first name, last name, and film count of the top 5 actors who have acted in the most films",
            "kanglish": "Jasti films li act maadida top 5 actors first name, last name mattu film count list madi",
            "kannada":  "ಅತಿ ಹೆಚ್ಚು ಚಲನಚಿತ್ರಗಳಲ್ಲಿ ನಟಿಸಿದ ಟಾಪ್ 5 ನಟರ ಮೊದಲ ಹೆಸರು, ಕೊನೆಯ ಹೆಸರು ಮತ್ತು ಚಲನಚಿತ್ರಗಳ ಸಂಖ್ಯೆಯನ್ನು ಪಟ್ಟಿ ಮಾಡಿ",
            "gold_sql": "SELECT a.first_name, a.last_name, COUNT(fa.film_id) AS film_count FROM actor a JOIN film_actor fa ON a.actor_id = fa.actor_id GROUP BY a.actor_id, a.first_name, a.last_name ORDER BY film_count DESC LIMIT 5;",
            "difficulty": "medium",
        },
        {
            "domain": "Geography",
            "english":  "Show the top {k} countries with the highest number of customers",
            "kanglish": "Jasti customers iruva top {k} countries show madi",
            "kannada":  "ಅತಿ ಹೆಚ್ಚು ಗ್ರಾಹಕರನ್ನು ಹೊಂದಿರುವ ಟಾಪ್ {k} ದೇಶಗಳನ್ನು ತೋರಿಸಿ",
            "gold_sql": "SELECT co.country, COUNT(cu.customer_id) AS customer_count FROM customer cu JOIN address a ON cu.address_id = a.address_id JOIN city ci ON a.city_id = ci.city_id JOIN country co ON ci.country_id = co.country_id GROUP BY co.country ORDER BY customer_count DESC LIMIT {k};",
            "difficulty": "hard",
        },
        {
            "domain": "Revenue",
            "english":  "What are the top 5 film categories by total rental revenue?",
            "kanglish": "Total rental revenue prakaara top 5 film categories yavu?",
            "kannada":  "ಒಟ್ಟು ಬಾಡಿಗೆ ಆದಾಯದ ಪ್ರಕಾರ ಟಾಪ್ 5 ಚಲನಚಿತ್ರ ವರ್ಗಗಳು ಯಾವುವು?",
            "gold_sql": "SELECT c.name AS category_name, SUM(p.amount) AS total_revenue FROM category c JOIN film_category fc ON c.category_id = fc.category_id JOIN inventory i ON fc.film_id = i.film_id JOIN rental r ON i.inventory_id = r.inventory_id JOIN payment p ON r.rental_id = p.rental_id GROUP BY c.name ORDER BY total_revenue DESC LIMIT 5;",
            "difficulty": "hard",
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
    print(f"  {n} questions across domains: Film, Category, Customer, Rental, Payment, Actor, Geography, Revenue")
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
    p.add_argument("--repair",      action="store_true",
                   help="Retry once with PostgreSQL error feedback if generated SQL fails")
    p.add_argument("--translate-model", metavar="TAG",
                   help="Optional Ollama model tag (e.g. gemma3:12b) to translate Kanglish/Kannada to English first")
    p.add_argument("--reeval",      metavar="RUN_DIR",
                   help="Re-evaluate an existing results run directory against live PostgreSQL without re-running LLMs")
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

    if args.reeval:
        run_path = Path(args.reeval)
        raw_file = run_path / "results_raw.json"
        if not raw_file.exists():
            print(f"❌ results_raw.json not found in {run_path}")
            sys.exit(1)
        ds = BenchmarkDataset(args.dataset)
        questions_by_id = {q.id: q for q in ds.questions}
        raw_items = json.loads(raw_file.read_text(encoding="utf-8"))
        model_results = [ModelResult(**item) for item in raw_items]
        qe = _build_executor(Config)
        evaluator = Evaluator(qe)
        eval_results = evaluator.evaluate_all(model_results, questions_by_id)
        summary = evaluator.compute_summary(eval_results)
        cfg_file = run_path / "config.json"
        config = json.loads(cfg_file.read_text(encoding="utf-8")) if cfg_file.exists() else {
            "models": args.models, "languages": args.languages, "questions_total": len(ds)
        }
        rg = ReportGenerator(output_dir=args.results_dir)
        out_dir = rg.save_run(model_results, eval_results, summary, config)
        qe.disconnect()
        print(f"✓ Re-evaluation complete → {out_dir / 'report.md'}")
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
        sa, schema_desc = _build_schema(Config)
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
        query_executor=qe if args.repair else None,
        schema_analyzer=sa if args.repair else None,
        enable_repair=args.repair,
        translator_model=args.translate_model,
    )

    # 5. Run all (model × question × language) — grouped by model to keep VRAM hot
    print("─"*65)
    print("  Running inference...\n")
    t_start = time.time()
    all_model_results = runner.run_all(questions, languages=args.languages)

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
