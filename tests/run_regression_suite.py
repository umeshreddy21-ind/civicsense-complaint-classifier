"""Exercise the live Flask preview route with the supplied fixed examples.

This is a small application regression check, not model selection, calibration
or evaluation on the preserved 123-row grouped holdout.
"""

from __future__ import annotations

import json
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path

from sqlalchemy import func, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path.cwd()))
sys.path.insert(1, str(ROOT))

from app import create_app
from database import Complaint, db


CASES = [
    ("Test 1", "Garbage has not been collected in our street for four days.", "sanitation"),
    ("Test 2", "There has been no drinking water supply in our area for five days.", "water_supply"),
    ("Test 3", "There is a large pothole on the main road near our school.", "roads"),
    ("Test 4", "Our locality has been without electricity since last night, and several houses are still facing power supply problems.", "electricity"),
    ("Test 5", "Government buses on our route are frequently skipping scheduled stops, leaving passengers waiting for a long time.", "transport"),
    ("Test 6", "The streetlights near our community park have not been working for several nights, making the road difficult to see after sunset.", "street_lighting"),
    ("Test 7", "I am unable to reset my private bank mobile application password and cannot access my banking account.", "out_of_scope"),
    ("Passport regression", "I want to apply for a new passport, but I am unable to book an appointment on the government website.", "out_of_scope"),
]


class ResultReader(HTMLParser):
    def __init__(self):
        super().__init__()
        self.label = None
        self.capture = None
        self.values = {}
        self.confidences = {}
        self.rejected = False
        self.in_result_card = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = set(attrs.get("class", "").split())
        if "result-rejection" in classes:
            self.rejected = True
        if tag == "article" and "result-card" in classes:
            self.in_result_card = True
        if self.in_result_card and "result-label" in classes:
            self.capture = "label"
        elif self.in_result_card and tag == "strong":
            self.capture = "prediction"
        elif self.in_result_card and tag == "b" and "confidence-row" not in classes:
            self.capture = "confidence"

    def handle_data(self, data):
        value = data.strip()
        if not value:
            return
        if self.capture == "label":
            labels = {
                "Complaint category": "category",
                "Suggested department": "department",
                "Predicted urgency": "urgency",
            }
            self.label = labels.get(value)
        elif self.capture == "prediction" and self.label:
            self.values[self.label] = value
        elif self.capture == "confidence" and self.label:
            self.confidences[self.label] = value

    def handle_endtag(self, tag):
        if tag in {"span", "b", "strong"}:
            self.capture = None
        if tag == "article":
            self.in_result_card = False
            self.label = None
            self.capture = None


def _normalized(value: str) -> str:
    return " ".join(value.replace("_", " ").casefold().split())


def main():
    with tempfile.TemporaryDirectory(dir=ROOT / "tests") as temp_dir:
        app = create_app({
            "TESTING": True,
            "SECRET_KEY": "regression-only-secret-key-with-more-than-32-bytes",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": False,
        })
        client = app.test_client()
        results = []
        for name, complaint, expected in CASES:
            response = client.post("/submit", data={"complaint_text": complaint})
            reader = ResultReader()
            reader.feed(response.get_data(as_text=True))
            accepted = not reader.rejected
            actual = reader.values.get("category") if accepted else "rejected"
            matches = (
                not accepted if expected == "out_of_scope"
                else accepted and _normalized(actual or "") == _normalized(expected)
            )
            results.append({
                "name": name,
                "expected_category": expected,
                "actual_category": actual,
                "actual_department": reader.values.get("department", "not shown"),
                "actual_urgency": reader.values.get("urgency", "not shown"),
                "calibrated_confidence_values_visible": reader.confidences,
                "rejected": reader.rejected,
                "matches_expected_behavior": bool(matches),
                "http_status": response.status_code,
            })
        with app.app_context():
            saved_rows = db.session.scalar(select(func.count(Complaint.id))) or 0

    report = {
        "route": "POST /submit using the shipped ComplaintClassifier and a no-save test config",
        "scope": "Application smoke examples only; no held-out model rows are read or used for tuning.",
        "public_preview_saved_rows_after_all_cases": saved_rows,
        "passed": sum(item["matches_expected_behavior"] for item in results),
        "failed": sum(not item["matches_expected_behavior"] for item in results),
        "results": results,
    }
    output = ROOT / "tests" / "application_regression_report.json"
    output.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
