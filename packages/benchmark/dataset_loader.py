"""
Benchmark Dataset Loader
========================
Loads benchmark questions from a JSON file.

Each question has three language variants (English, Kanglish, Kannada),
a hand-written gold SQL, and optional difficulty / domain tags.

Expected JSON schema  (benchmark/data/questions.json):
[
  {
    "id": "Q001",
    "domain": "Film",
    "difficulty": "easy",
    "english":   "How many films are there for each rating?",
    "kanglish":  "Prati rating ge eshtu films ive count madi",
    "kannada":   "ಪ್ರತಿ ರೇಟಿಂಗ್‌ಗೆ ಎಷ್ಟು ಚಲನಚಿತ್ರಗಳಿವೆ?",
    "gold_sql":  "SELECT f.rating, COUNT(*) AS film_count FROM film f GROUP BY f.rating ORDER BY film_count DESC LIMIT 20;",
    "notes":     "Optional free-text note"
  },
  ...
]
"""

from __future__ import annotations

import json
import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


SUPPORTED_LANGUAGES = ("english", "kanglish", "kannada")


@dataclass
class BenchmarkQuestion:
    id:          str
    domain:      str
    difficulty:  str                  # easy | medium | hard
    english:     str
    kanglish:    str
    kannada:     str
    gold_sql:    str
    notes:       str = ""

    def get_text(self, language: str) -> str:
        """Return question text for the requested language."""
        lang = language.lower()
        if lang not in SUPPORTED_LANGUAGES:
            raise ValueError(f"Unsupported language '{lang}'. Choose from {SUPPORTED_LANGUAGES}")
        return getattr(self, lang)

    def as_dict(self) -> dict:
        return {
            "id":         self.id,
            "domain":     self.domain,
            "difficulty": self.difficulty,
            "english":    self.english,
            "kanglish":   self.kanglish,
            "kannada":    self.kannada,
            "gold_sql":   self.gold_sql,
            "notes":      self.notes,
        }


class BenchmarkDataset:
    """
    Loads and filters benchmark questions.

    Usage
    -----
    ds = BenchmarkDataset("benchmark/data/questions.json")
    for q in ds.filter(difficulty="easy"):
        print(q.english, q.gold_sql)
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.questions: List[BenchmarkQuestion] = []
        self._load()

    # ------------------------------------------------------------------
    def _load(self) -> None:
        if not self.path.exists():
            raise FileNotFoundError(
                f"Benchmark dataset not found: {self.path}\n"
                f"Create it at that path or run:  python benchmark_runner.py --create-sample"
            )
        with open(self.path, encoding="utf-8") as f:
            raw = json.load(f)
        self.questions = [BenchmarkQuestion(**item) for item in raw]
        print(f"✓ Loaded {len(self.questions)} benchmark questions from {self.path}")

    # ------------------------------------------------------------------
    def filter(
        self,
        difficulty: Optional[str] = None,
        domain: Optional[str] = None,
        ids: Optional[List[str]] = None,
    ) -> List[BenchmarkQuestion]:
        """Return a filtered subset of questions."""
        qs = self.questions
        if difficulty:
            qs = [q for q in qs if q.difficulty.lower() == difficulty.lower()]
        if domain:
            qs = [q for q in qs if q.domain.lower() == domain.lower()]
        if ids:
            id_set = set(ids)
            qs = [q for q in qs if q.id in id_set]
        return qs

    # ------------------------------------------------------------------
    def save(self, path: Optional[str | Path] = None) -> None:
        """Persist questions back to JSON (after manual annotation)."""
        dest = Path(path) if path else self.path
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            json.dump([q.as_dict() for q in self.questions], f, ensure_ascii=False, indent=2)
        print(f"✓ Dataset saved → {dest}")

    # ------------------------------------------------------------------
    def to_csv(self, path: str | Path) -> None:
        """Export dataset to CSV for manual annotation in Excel / Sheets."""
        dest = Path(path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=[
                "id", "domain", "difficulty", "english", "kanglish", "kannada", "gold_sql", "notes"
            ])
            writer.writeheader()
            for q in self.questions:
                writer.writerow(q.as_dict())
        print(f"✓ Dataset exported to CSV → {dest}")

    # ------------------------------------------------------------------
    @classmethod
    def from_csv(cls, csv_path: str | Path, json_path: str | Path) -> "BenchmarkDataset":
        """Import from a CSV (e.g. filled in Google Sheets) and save as JSON."""
        rows = []
        with open(csv_path, encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                rows.append(row)
        dest = Path(json_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
        print(f"✓ Imported {len(rows)} questions from CSV → {dest}")
        return cls(dest)

    # ------------------------------------------------------------------
    def stats(self) -> dict:
        """Return summary statistics of the dataset."""
        from collections import Counter
        return {
            "total": len(self.questions),
            "by_difficulty": dict(Counter(q.difficulty for q in self.questions)),
            "by_domain":     dict(Counter(q.domain     for q in self.questions)),
        }

    def __len__(self) -> int:
        return len(self.questions)

    def __iter__(self):
        return iter(self.questions)
