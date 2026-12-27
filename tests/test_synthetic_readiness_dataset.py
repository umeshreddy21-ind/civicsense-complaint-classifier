"""Validate the independent synthetic evaluation dataset without tuning models."""

import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DATASET = ROOT / "tests" / "fixtures" / "production_readiness_synthetic.jsonl"
SUPPORTED = {
    "water_supply", "sanitation", "roads", "electricity", "street_lighting",
    "transport", "drainage", "certificates", "public_health", "welfare",
}
REQUIRED_GROUPS = {
    "supported_clear", "supported_noisy", "supported_boundary", "unsupported_shopping",
    "unsupported_passport_travel", "unsupported_private_service", "unsupported_noisy",
    "civic_mention_unrelated", "general_question", "ambiguous_incomplete",
}


class SyntheticReadinessDatasetTests(unittest.TestCase):
    def test_examples_are_labeled_synthetic_and_cover_requested_groups(self):
        rows = [json.loads(line) for line in DATASET.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertGreaterEqual(len(rows), 90)
        self.assertEqual(len({row["id"] for row in rows}), len(rows))
        self.assertEqual({row["group"] for row in rows}, REQUIRED_GROUPS)
        self.assertTrue(all(row["evaluation_only"] is True for row in rows))
        self.assertTrue(all(row["source"] == "manually_authored_synthetic" for row in rows))
        self.assertTrue(all(row["text"].strip() and row["reason"].strip() for row in rows))
        supported_labels = {row["expected_label"] for row in rows if row["group"].startswith("supported_")}
        self.assertEqual(supported_labels, SUPPORTED)
        self.assertTrue(all(row["expected_label"] == "rejected" for row in rows if row["group"].startswith(("unsupported_", "civic_", "general_", "ambiguous_"))))


if __name__ == "__main__":
    unittest.main()
