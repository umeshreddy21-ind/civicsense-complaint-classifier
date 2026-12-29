"""Regression cases supplied by users are never scored as independent evaluation."""
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from model import ComplaintClassifier
from database import Complaint, ComplaintStatusHistory, db
from scope_gate.intent import AMBIGUOUS, UNSUPPORTED
from test_workflow import complaint_form, create_test_app, register

LAPTOP = "My laptop battery drains within 30 minutes even after fully charging it. Please repair it."
VAGUE = "Something is wrong again. Please help immediately."


class IntentChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = ComplaintClassifier()

    def test_owner_examples_and_genuine_civic_repairs(self):
        for label, text in [
            ("street_lighting", "The streetlight outside the laptop repair shop is broken."),
            ("roads", "There is a pothole outside the bank."),
            ("roads", "Please repair the potholes near my house."),
            ("electricity", "My entire locality has no electricity."),
            ("sanitation", "Garbage has not been collected near the shopping mall."),
            ("transport", "The bus service is irregular near the phone store."),
            ("drainage", "The drain next to the electronics shop is blocked."),
            ("welfare", "My pension has been delayed for the third month."),
            ("certificates", "Please correct the name on my birth certificate."),
            ("public_health", "There is no doctor in the public clinic."),
            ("water_supply", "There is no drinking water in our neighborhood."),
        ]:
            with self.subTest(category=label, text=text):
                result = self.model.predict(text)
                self.assertTrue(result["accepted"], result.get("message"))
                self.assertEqual(result["category"]["value"], label)
                self.assertEqual(result["department"]["value"], self.model.metadata["category_department_mapping"][label])

    def test_private_repairs_and_other_unsupported_intents(self):
        for text in [
            LAPTOP, f"“{LAPTOP}”", LAPTOP.split(".")[0], "My laptop battery drains quickly.",
            "Please repair my phone.", "My laptop is not charging.", "My phone screen is broken.",
            "My bank account is blocked.", "I need to open a new bank account and apply for a credit card.",
            "My car needs repair near the bus stop.", "My food delivery never reached me.",
            "Can you write an essay about drainage?", "I lost the password to my gaming account.",
            "My flight was cancelled.", "Please help me renew my passport.",
            "I cannot get into my Instagram account.", "My friend wants relationship advice.",
            "My headphones stopped working.", "Customer support won't fix my wifi.",
            "My courier refuses a refund for my order.",
        ]:
            with self.subTest(text=text):
                self.assertEqual(self.model.predict(text),
                                 {"accepted": False, "status": "rejected", "message": UNSUPPORTED})

    def test_unclear_and_nonsense(self):
        for text in [VAGUE, "Please repair it.", "qqq zzz xx123 !!!", "1234567890987654321",
                     "The service has not worked properly for several days."]:
            with self.subTest(text=text):
                self.assertEqual(self.model.predict(text),
                                 {"accepted": False, "status": "rejected", "message": AMBIGUOUS})

    def test_long_preview_is_not_truncated_and_favicon_loads(self):
        app = create_test_app(None, classifier=self.model)
        client = app.test_client()
        icon = client.get("/favicon.ico")
        self.assertEqual(icon.status_code, 200)
        self.assertEqual(icon.mimetype, "image/svg+xml")
        icon.close()
        response = client.post("/submit", data={"complaint_text": "Pothole " * 630})
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(b"Predicted urgency", response.data)

    def test_same_rejections_in_both_routes_no_storage_or_routing(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as directory:
            app = create_test_app(directory, classifier=self.model)
            client = app.test_client()
            self.assertEqual(register(client).status_code, 302)
            with patch("app.route_for_category") as route:
                for text, msg in [(LAPTOP, UNSUPPORTED), (VAGUE, AMBIGUOUS), ("Fix it", AMBIGUOUS)]:
                    for path, data in [("/submit", {"complaint_text": text}), ("/complaints/new", complaint_form(text))]:
                        with self.subTest(text=text, path=path):
                            res = client.post(path, data=data)
                            self.assertIn(res.status_code, (200, 400))
                            self.assertIn(msg.encode(), res.data)
                            for content in (b"Suggested department", b"Predicted urgency", b"result-card", b"progressbar"):
                                self.assertNotIn(content, res.data)
                route.assert_not_called()
            with app.app_context():
                self.assertEqual(Complaint.query.count(), 0)
                self.assertEqual(ComplaintStatusHistory.query.count(), 0)
                db.session.remove()
                db.engine.dispose()
