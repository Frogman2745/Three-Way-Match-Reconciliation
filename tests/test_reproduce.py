"""Reproducibility checks: anyone can rerun the published results.

1. The frozen audit database is the one recorded at the freeze (SHA-256).
2. Rescoring that database against ground_truth/ gives the published numbers.
3. The seeded generator rebuilds ground_truth/ byte for byte.

Standard library only: python -m unittest discover -s tests -v
"""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN_SHA256 = "39412c58071cdf98c782a123c7d84ad633fe75131e5c4d769d0c565c9ef799f4"  # docs/audit_provenance.md


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(script, cwd):
    subprocess.run([sys.executable, script], cwd=cwd, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


class FrozenAudit(unittest.TestCase):
    def test_frozen_database_matches_the_recorded_hash(self):
        self.assertEqual(sha256(ROOT / "data/raw/retardant_ops.audit_frozen.db"), FROZEN_SHA256)


class Scoring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        shutil.copytree(ROOT, cls.tmp / "p", ignore=shutil.ignore_patterns(".git"))
        run("scoring/score_audit.py", cls.tmp / "p")
        cls.summary = json.loads((cls.tmp / "p/scoring/summary.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_published_headline_numbers(self):
        s = self.summary
        self.assertEqual(s["findings"], 200)
        self.assertEqual(s["distinct_records"], 191)
        self.assertEqual(s["precision_lenient"], 0.96)
        self.assertEqual(s["recall_lenient"], 0.8444)
        self.assertEqual(s["precision_strict"], 0.66)
        self.assertEqual(s["recall_strict"], 0.7)

    def test_rescoring_matches_the_committed_summary(self):
        committed = json.loads((ROOT / "scoring/summary.json").read_text(encoding="utf-8"))
        self.assertEqual(self.summary, committed)


class GroundTruth(unittest.TestCase):
    def test_generator_rebuilds_the_answer_key_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "p"
            shutil.copytree(ROOT, copy, ignore=shutil.ignore_patterns(".git"))
            run("generator/build.py", copy)
            for name in ("ground_truth.csv", "injection_summary.csv", "row_changes.csv"):
                self.assertEqual(sha256(copy / "ground_truth" / name),
                                 sha256(ROOT / "ground_truth" / name), name)


if __name__ == "__main__":
    unittest.main()
