"""Standalone test & evaluation runner.

Run:
    .\.venv\Scripts\python.exe test_matcher.py [--live]

Without --live (default): Uses fixtures from data/fixtures/ only (offline, fast).
With --live: Hits Blockchair API for all held-out addresses (requires network).
"""

import sys
import os
import csv
from pathlib import Path

# Add project root to path so imports work without installing the package
sys.path.insert(0, str(Path(__file__).resolve().parent))

import unittest
from app.services.matcher import (
    get_cluster_index,
    run_matcher,
    CLUSTER_FILE,
    SCORE_DIRECT,
    SCORE_HOP_1,
    CONFIDENCE_THRESHOLD,
    MARGIN_THRESHOLD,
)
from app.services.blockchair import CACHE_DIR, FIXTURE_DIR

# ─────────────────────────────────────────────────────────────────────────────
# Unit tests
# ─────────────────────────────────────────────────────────────────────────────

class TestClusterLoad(unittest.TestCase):
    def test_cluster_file_exists(self):
        self.assertTrue(CLUSTER_FILE.is_file(), f"Cluster file missing: {CLUSTER_FILE}")

    def test_cluster_not_empty(self):
        index = get_cluster_index()
        self.assertGreater(len(index), 0, "Cluster index is empty")

    def test_no_held_out_addresses_in_runtime_cluster(self):
        """No positive held-out wallet may leak into runtime labels."""
        test_file = Path(__file__).resolve().parent / "data" / "test_wallets.csv"
        with test_file.open(encoding="utf-8-sig", newline="") as fh:
            held_out = {
                row["address"].strip().lower()
                for row in csv.DictReader(fh)
                if row["category"].strip() == "positive"
            }
        index = get_cluster_index()
        leak = held_out & set(index.keys())
        self.assertEqual(len(leak), 0, f"Runtime cluster contains held-out addresses: {leak}")

    def test_known_binance_in_cluster(self):
        index = get_cluster_index()
        # Binance 7 – should be present as a cluster label
        self.assertIn("0xbe0eb53f46cd790cd13851d5eff43d12404d33e8", index)

    def test_known_coinbase_in_cluster(self):
        index = get_cluster_index()
        self.assertIn("0x503828976d22510aad0201ac7ec88293211d23da", index)

    def test_score_constants(self):
        self.assertEqual(SCORE_DIRECT, 60)
        self.assertEqual(SCORE_HOP_1, 30)
        self.assertEqual(CONFIDENCE_THRESHOLD, 70)
        self.assertEqual(MARGIN_THRESHOLD, 15)


class TestFixtureBasedMatching(unittest.TestCase):
    """Tests that run using fixture data only (no network required)."""

    def _has_fixture(self, address: str) -> bool:
        return (FIXTURE_DIR / f"addr_{address.lower()}.json").is_file()

    def test_binance15_attributed_if_fixture_exists(self):
        addr = "0x21a31ee1afc51d94c2efccaa2092ad1028285549"
        if not self._has_fixture(addr):
            self.skipTest("No fixture – run with --live once to populate cache")
        result = run_matcher(addr)
        self.assertEqual(result.vasp_name, "Binance",
                         f"Expected Binance, got: {result.vasp_name} ({result.confidence})")
        self.assertTrue(result.is_attributed)
        self.assertGreaterEqual(result.confidence, CONFIDENCE_THRESHOLD)

    def test_uniswap_router_not_attributed(self):
        addr = "0x68b3465833fb72a70ecdf485e0e4c7bd8665fc45"  # Uniswap v3 router
        if not self._has_fixture(addr):
            self.skipTest("No fixture – run with --live once to populate cache")
        result = run_matcher(addr)
        # Uniswap router should NOT be attributed to an exchange
        self.assertFalse(result.is_attributed,
                         f"Uniswap router should not be attributed; got {result.vasp_name} conf={result.confidence}")

    def test_unknown_address_safe_failure(self):
        """A random address with no transactions should fail safely."""
        # Use a well-known but non-VASP address: Ethereum dev fund
        addr = "0x00000000219ab540356cbb839cbe05303d7705fa"
        result = run_matcher(addr)
        # Either fails safely or attributes correctly — just must not crash
        self.assertIsNotNone(result.vasp_name)
        self.assertIsInstance(result.confidence, int)


# ─────────────────────────────────────────────────────────────────────────────
# Full evaluation (uses run_evaluation)
# ─────────────────────────────────────────────────────────────────────────────

def run_full_evaluation():
    from app.services.evaluator import run_evaluation
    print("\n" + "=" * 60)
    print("  RUNNING HELD-OUT EVALUATION SUITE")
    print("=" * 60)
    report = run_evaluation(verbose=True)
    return report


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    live_mode = "--live" in sys.argv

    print("=" * 60)
    print("  VASP Graph Matcher — Unit Tests")
    print("=" * 60)

    # Run unit tests
    loader = unittest.TestLoader()
    suite = loader.loadTestsFromTestCase(TestClusterLoad)
    suite.addTests(loader.loadTestsFromTestCase(TestFixtureBasedMatching))
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)

    # Run evaluation
    if live_mode:
        print("\n[--live] Fetching from Blockchair API for all test wallets…")
    else:
        print("\n[offline] Using fixture/cache data only. Use --live for live API fetches.")

    try:
        report = run_full_evaluation()
        sys.exit(0 if result.wasSuccessful() else 1)
    except Exception as exc:
        print(f"\nEvaluation failed: {exc}", file=sys.stderr)
        sys.exit(1)
