"""Evaluation pipeline.

Loads data/test_wallets.csv, runs the matcher on each held-out address,
and computes Precision, Recall, Top-3 Accuracy, and False-Positive Rate.

Usage:
    python -m app.services.evaluator
    -- or from test_matcher.py --
"""

from __future__ import annotations

import csv
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.services.matcher import run_matcher

BASE_DIR = Path(__file__).resolve().parent.parent.parent
TEST_FILE = BASE_DIR / "data" / "test_wallets.csv"


@dataclass
class EvalRow:
    address: str
    expected_vasp: str
    category: str  # "positive" or "negative_control"


@dataclass
class EvalResult:
    address: str
    expected: str
    predicted: str
    top3: list[str]
    confidence: int
    is_attributed: bool
    category: str

    @property
    def correct(self) -> bool:
        return self.predicted == self.expected

    @property
    def in_top3(self) -> bool:
        return self.expected in self.top3

    @property
    def is_tp(self) -> bool:
        return self.category == "positive" and self.correct

    @property
    def is_fp(self) -> bool:
        return self.category == "negative_control" and self.is_attributed

    @property
    def is_tn(self) -> bool:
        return self.category == "negative_control" and not self.is_attributed

    @property
    def is_fn(self) -> bool:
        return self.category == "positive" and not self.correct


@dataclass
class EvalReport:
    results: list[EvalResult]

    @property
    def precision(self) -> float:
        tp = sum(1 for r in self.results if r.is_tp)
        fp = sum(1 for r in self.results if r.is_fp)
        return tp / (tp + fp) if (tp + fp) > 0 else 0.0

    @property
    def recall(self) -> float:
        tp = sum(1 for r in self.results if r.is_tp)
        fn = sum(1 for r in self.results if r.is_fn)
        return tp / (tp + fn) if (tp + fn) > 0 else 0.0

    @property
    def top3_accuracy(self) -> float:
        positives = [r for r in self.results if r.category == "positive"]
        if not positives:
            return 0.0
        return sum(1 for r in positives if r.in_top3) / len(positives)

    @property
    def fpr(self) -> float:
        fp = sum(1 for r in self.results if r.is_fp)
        tn = sum(1 for r in self.results if r.is_tn)
        return fp / (fp + tn) if (fp + tn) > 0 else 0.0

    def print_report(self, file=sys.stdout):
        sep = "=" * 60
        print(sep, file=file)
        print("  VASP GRAPH MATCHER — EVALUATION REPORT", file=file)
        print(sep, file=file)
        print(f"  Test cases      : {len(self.results)}", file=file)
        positives = [r for r in self.results if r.category == "positive"]
        negatives = [r for r in self.results if r.category == "negative_control"]
        print(f"  Positive cases  : {len(positives)}", file=file)
        print(f"  Negative controls: {len(negatives)}", file=file)
        print("", file=file)
        print("  METRICS", file=file)
        print(f"  Precision    : {self.precision:.2%}", file=file)
        print(f"  Recall       : {self.recall:.2%}", file=file)
        print(f"  Top-3 Acc.   : {self.top3_accuracy:.2%}", file=file)
        print(f"  FPR          : {self.fpr:.2%}", file=file)
        print("", file=file)
        print("  DETAILED RESULTS", file=file)
        print("-" * 60, file=file)
        for r in self.results:
            status = "✓ TP" if r.is_tp else ("✗ FP" if r.is_fp else ("✗ FN" if r.is_fn else "✓ TN"))
            t3 = "top3" if r.in_top3 else "    "
            print(
                f"  {r.address[:16]}…  expected={r.expected:<30}  pred={r.predicted:<30}  "
                f"conf={r.confidence:3d}  {t3}  [{status}]",
                file=file,
            )
        print(sep, file=file)


def _load_test_rows() -> list[EvalRow]:
    rows: list[EvalRow] = []
    if not TEST_FILE.is_file():
        print(f"[evaluator] test file not found: {TEST_FILE}", file=sys.stderr)
        return rows
    with TEST_FILE.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            rows.append(EvalRow(
                address=row["address"].strip().lower(),
                expected_vasp=row["expected_vasp"].strip(),
                category=row["category"].strip(),
            ))
    return rows


def run_evaluation(verbose: bool = True) -> EvalReport:
    rows = _load_test_rows()
    results: list[EvalResult] = []

    for i, row in enumerate(rows, 1):
        if verbose:
            print(f"[{i}/{len(rows)}] Analysing {row.address[:18]}… (expected: {row.expected_vasp})")
        try:
            t0 = time.time()
            match = run_matcher(row.address)
            elapsed = time.time() - t0
            top3 = [c.name for c in match.candidates[:3]]
            result = EvalResult(
                address=row.address,
                expected=row.expected_vasp,
                predicted=match.vasp_name,
                top3=top3,
                confidence=match.confidence,
                is_attributed=match.is_attributed,
                category=row.category,
            )
            if verbose:
                icon = "✓" if result.correct else "✗"
                print(f"    {icon} predicted={match.vasp_name}  conf={match.confidence}  ({elapsed:.1f}s)")
        except Exception as exc:
            if verbose:
                print(f"    ERROR: {exc}")
            result = EvalResult(
                address=row.address,
                expected=row.expected_vasp,
                predicted="Error",
                top3=[],
                confidence=0,
                is_attributed=False,
                category=row.category,
            )
        results.append(result)

    report = EvalReport(results)
    if verbose:
        report.print_report()
    return report


if __name__ == "__main__":
    run_evaluation()
