"""Smoke checks for the shipped classifier artifacts and honest confidence values."""

import unittest

from model import ComplaintClassifier


class ModelArtifactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.classifier = ComplaintClassifier()

    def test_shipped_models_are_ready(self):
        self.assertTrue(self.classifier.ready)

    def test_supported_complaint_returns_calibrated_predictions(self):
        result = self.classifier.predict("Garbage has not been collected in our street for four days.")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["category"]["value"], "sanitation")
        for target in ("category", "department", "urgency"):
            self.assertGreaterEqual(result[target]["confidence"], 0.0)
            self.assertLessEqual(result[target]["confidence"], 1.0)
            self.assertIn(result[target]["confidence_level"], {"High confidence", "Moderate confidence", "Low confidence"})

    def test_private_bank_complaint_is_rejected_without_predictions(self):
        result = self.classifier.predict("I am unable to reset my private bank mobile application password and cannot access my banking account.")
        self.assertFalse(result["accepted"])
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["message"], "This issue does not fall under the supported civic service categories. Please submit a civic-related complaint.")
        self.assertNotIn("category", result)
        self.assertNotIn("department", result)
        self.assertNotIn("urgency", result)

    def test_passport_example_is_rejected_but_is_not_independent_evidence(self):
        result = self.classifier.predict("I want to apply for a new passport, but I am unable to book an appointment on the government website.")
        self.assertFalse(result["accepted"])
        self.assertIn("passport-appointment-known-regression", self.classifier.metadata["out_of_scope"]["negative_threshold_validation_ids"])


if __name__ == "__main__":
    unittest.main()
