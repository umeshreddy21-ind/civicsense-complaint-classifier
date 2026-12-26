"""Classifier-scope regressions and homepage/model label consistency checks."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from app import create_app
from model import ComplaintClassifier


ROOT = Path(__file__).resolve().parents[1]


class ScopeGateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.classifier = ComplaintClassifier()

    def test_homepage_categories_match_every_trained_label(self):
        app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "scope-test-secret-key-that-is-long-enough",
                "SQLALCHEMY_DATABASE_URI": "sqlite://",
            },
            classifier=self.classifier,
        )
        response = app.test_client().get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Supported Complaint Categories", response.data)
        found = re.findall(rb'data-category-label="([a-z_]+)"', response.data)
        self.assertEqual(set(value.decode() for value in found), set(self.classifier.category_labels))
        self.assertEqual(len(found), len(self.classifier.category_labels))
        expected_names = (
            b"Water Supply", b"Sanitation", b"Roads", b"Electricity", b"Street Lighting",
            b"Public Transport", b"Drainage", b"Certificates", b"Public Health", b"Welfare",
        )
        for name in expected_names:
            with self.subTest(category=name.decode()):
                self.assertIn(name, response.data)
        with app.app_context():
            from database import db
            db.session.remove()
            for engine in db.engines.values():
                engine.dispose()

    def test_real_supported_examples_are_not_rejected_by_the_scope_gate(self):
        examples = {
            "water_supply": "No water supply has reached our locality today.",
            "sanitation": "Garbage collection has not happened on our street for four days.",
            "roads": "Large potholes on the public road need repair.",
            "electricity": "There has been no electricity in our locality since morning.",
            "street_lighting": "Streetlights have stopped working on our road.",
            "transport": "Government buses are not stopping at our bus stop.",
            "drainage": "The municipal drainage channel is blocked and overflowing.",
            "certificates": "The government office has not issued my birth certificate.",
            "public_health": "The public health centre in our ward has no doctor today.",
            "welfare": "My government pension payment has not arrived this month.",
        }
        self.assertEqual(set(examples), set(self.classifier.category_labels))
        for expected, text in examples.items():
            with self.subTest(category=expected):
                result = self.classifier.predict(text)
                self.assertTrue(result["accepted"], result.get("message", ""))

    def test_known_supported_electricity_transport_and_lighting_variants_are_accepted(self):
        examples = (
            "Our street is experiencing frequent power cuts.",
            "The electricity supply keeps going off every evening.",
            "The streetlights near our house are not turning on.",
            "Several streetlights in our locality need repair.",
            "Buses on our route are frequently delayed.",
            "Our area has very limited public bus service.",
        )
        for text in examples:
            with self.subTest(text=text):
                self.assertTrue(self.classifier.predict(text)["accepted"])

    def test_unsupported_bank_and_passport_requests_are_rejected(self):
        examples = (
            "I am unable to reset my private bank mobile application password and cannot access my banking account.",
            "I want to apply for a new passport, but I am unable to book an appointment on the government website.",
            "My passport renewal portal will not accept the photograph for my travel document.",
            "I need to check the status of my passport application on the national travel site.",
        )
        for text in examples:
            with self.subTest(text=text):
                result = self.classifier.predict(text)
                self.assertFalse(result["accepted"])
                self.assertNotIn("department", result)

    def test_passport_office_as_location_does_not_trigger_passport_intent_guard(self):
        text = "The public streetlights outside the passport office have been broken for several nights."
        result = self.classifier.predict(text)
        self.assertTrue(result["accepted"], result.get("message", ""))

    def test_ambiguous_text_returns_a_valid_classifier_response(self):
        result = self.classifier.predict("The service has not worked properly for several days.")
        self.assertIn(result.get("accepted"), (True, False))
        if result["accepted"]:
            self.assertIn(result["category"]["value"], self.classifier.category_labels)
        else:
            self.assertIn("message", result)

    def test_synthetic_scope_data_are_separate_and_labelled(self):
        import json

        def read(name):
            path = ROOT / "scope_gate" / name
            return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

        training = read("synthetic_training_negatives.jsonl")
        development = read("development_validation.jsonl")
        final = read("independent_evaluation.jsonl")
        self.assertEqual(len(training), 30)
        self.assertEqual(len(development), 58)
        self.assertEqual(len(final), 70)
        for rows in (training, development, final):
            self.assertTrue(all(row.get("synthetic") is True for row in rows))
            self.assertEqual(len({row["id"] for row in rows}), len(rows))
        training_text = {row["text"].casefold() for row in training}
        dev_text = {row["text"].casefold() for row in development}
        final_text = {row["text"].casefold() for row in final}
        self.assertFalse(training_text & dev_text)
        self.assertFalse(training_text & final_text)
        self.assertFalse(dev_text & final_text)


if __name__ == "__main__":
    unittest.main()
