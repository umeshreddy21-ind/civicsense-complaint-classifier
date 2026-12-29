"""Application behavior tests; fixtures here are not model-evaluation data."""

import io
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd
from PIL import Image
from sqlalchemy import inspect, select
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import check_password_hash

from app import create_app
from database import Complaint, ComplaintStatusHistory, User, db
from email_preview import PREVIEW_STATUS
from prepare_dataset import prepare_rows
from routing import DEPARTMENT_EMAILS, route_for_category
from migrations.complaint_status_history import downgrade as downgrade_status_history
from migrations.complaint_status_history import upgrade as upgrade_status_history


ROOT = Path(__file__).resolve().parents[1]
_TEST_APPS = []
SUPPORTED_LABELS = (
    "water_supply", "sanitation", "roads", "electricity", "street_lighting",
    "transport", "drainage", "certificates", "public_health", "welfare",
)


class StubClassifier:
    ready = True
    category_labels = SUPPORTED_LABELS

    def __init__(self, category="sanitation", accepted=True, urgency="medium"):
        self.category = category
        self.accepted = accepted
        self.urgency = urgency

    def predict(self, text):
        if not self.accepted:
            return {"accepted": False, "status": "rejected", "message": "This description is outside supported civic services."}
        dept = {
            "water_supply": "Water Supply Department", "sanitation": "Sanitation Department",
            "roads": "Roads Department", "electricity": "Electricity Department",
            "street_lighting": "Electricity Department", "transport": "Transport Department",
            "drainage": "Drainage Department", "certificates": "General Services Department",
            "public_health": "Public Health Department", "welfare": "Welfare Department",
        }.get(self.category, "General Services Department")
        return {
            "accepted": True,
            "status": "accepted",
            "assessment": "Validation-based demonstration prediction.",
            "category": {"value": self.category, "confidence": 0.72, "confidence_level": "Moderate confidence"},
            "department": {"value": dept, "confidence": 0.66, "confidence_level": "Moderate confidence"},
            "urgency": {"value": self.urgency, "confidence": 0.61, "confidence_level": "Moderate confidence"},
        }


def create_test_app(directory, *, classifier=None, csrf=False):
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret-key-that-is-at-least-32-characters-long",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": csrf,
        },
        classifier=classifier or StubClassifier(),
    )
    with app.app_context():
        with db.engine.begin() as connection:
            upgrade_status_history(connection)
        app.extensions["complaint_status_history_ready"] = True
    _TEST_APPS.append(app)
    return app


def register(client, email="person@example.test", *, password="correct horse battery staple"):
    return client.post("/register", data={
        "full_name": "Test Person", "email": email, "phone_number": "555-0100",
        "password": password, "profile_consent": "yes",
    })


def complaint_form(description="The bins have not been collected for four days."):
    return {
        "complaint_description": description,
        "district": "North District", "city": "Example City", "area": "Parkside",
        "street_address": "12 Sample Road", "landmark": "Near the park",
        "complaint_consent": "yes",
    }


class WorkflowTests(unittest.TestCase):
    @classmethod
    def tearDownClass(cls):
        for test_app in _TEST_APPS:
            try:
                with test_app.app_context():
                    db.session.remove()
                    for engine in db.engines.values():
                        engine.dispose()
            except Exception:
                pass
        _TEST_APPS.clear()
        super().tearDownClass()

    def test_conversion_uses_gloss_and_excludes_untranslated_tamil(self):
        records = [
            ["English street issue", "English street issue", "English street issue", "english", "roads", "Roads Department", "low", "service_delay", "train"],
            ["குப்பை எடுக்கவில்லை", "குப்பை எடுக்கவில்லை", "Garbage was not collected", "tamil", "sanitation", "Sanitation Department", "high", "public_hazard", "train"],
            ["kuppai edukkala", "kuppai edukkala", "Garbage has not been collected", "tanglish", "sanitation", "Sanitation Department", "medium", "service_delay", "train"],
            ["bus late ah", "bus late ah", "The bus is late", "code_mixed", "transport", "Transport Department", "medium", "service_delay", "test"],
            ["தண்ணீர் இல்லை", "தண்ணீர் இல்லை", "தண்ணீர் இல்லை", "tamil", "water_supply", "Water Supply Department", "high", "service_failure", "train"],
        ]
        columns = ["raw_text", "normalized_text", "english_gloss", "language_type", "category", "department", "urgency", "severity", "split"]
        prepared, report, _ = prepare_rows(pd.DataFrame(records, columns=columns))
        self.assertEqual(len(prepared), 4)
        tanglish = prepared[prepared["original_language"] == "tanglish"].iloc[0]
        self.assertEqual(tanglish["complaint_text_en"], "Garbage has not been collected")
        self.assertEqual(report["exclusion_reasons"].get("translation_contains_tamil_script"), 1)
        self.assertTrue(report["validation_passed"])

    def test_homepage_copy_preview_only_and_rejection(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            client = app.test_client()
            home = client.get("/")
            self.assertEqual(home.status_code, 200)
            self.assertEqual(home.headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(home.headers["X-Frame-Options"], "DENY")
            self.assertIn("frame-ancestors 'none'", home.headers["Content-Security-Policy"])
            self.assertIn("script-src 'self'", home.headers["Content-Security-Policy"])
            self.assertIn(b"Smarter classification for better civic services.", home.data)
            self.assertNotIn(b"Natural Language Processing and machine learning", home.data)
            self.assertNotIn(b"independent prototype, not a government portal", home.data)
            self.assertNotIn(b"AI suggestions, not official decisions", home.data)
            self.assertNotIn(b"Public preview text is not saved or forwarded", home.data)
            self.assertNotIn(b"passwords, payment details", home.data)
            self.assertNotIn("Private preview · Public descriptions are not stored".encode(), home.data)
            self.assertNotIn(b"A prototype for exploring AI-assisted civic service triage.", home.data)
            self.assertNotIn(b"Independent Student Project", home.data)
            for removed in (b"Built for learning.", b"This site is not connected to a government office", b"Your text is used to generate this preview and is not saved to complaint history.", b"AI suggestions are for demonstration only.", b"Please review them before using them."):
                self.assertNotIn(removed, home.data)
            response = client.post("/submit", data={"complaint_text": "Garbage has not been collected for four days."})
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"Prediction results", response.data)
            self.assertIn(b"Sanitation Department", response.data)
            self.assertNotIn(b"These are AI suggestions, not official decisions", response.data)
            self.assertNotIn(b"This public preview was not saved or sent to a department", response.data)
            for removed in (
                b"Describe a civic service issue in English.",
                b"Examples of issues this model is trained to recognize",
                b"Preview only",
                b"PREVIEW ONLY",
                b"Review the suggested direction",
                b"This recommendation passed the validation-based scope",
                b"AI suggestions are not official determinations or guaranteed outcomes.",
                b"No complaint was saved or sent.",
            ):
                self.assertNotIn(removed, response.data)
            with app.app_context():
                self.assertEqual(db.session.scalar(select(db.func.count(Complaint.id))), 0)

            reject_app = create_test_app(directory, classifier=StubClassifier(accepted=False))
            rejected = reject_app.test_client().post("/submit", data={"complaint_text": "I cannot reset my bank application password."})
            self.assertEqual(rejected.status_code, 200)
            self.assertIn(b"outside supported civic services", rejected.data)
            self.assertNotIn(b"Predicted urgency", rejected.data)

    def test_registration_login_password_hash_duplicate_and_profile(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            client = app.test_client()
            response = register(client)
            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.headers["Location"], "/dashboard")
            with app.app_context():
                user = db.session.scalar(select(User).where(User.email == "person@example.test"))
                self.assertTrue(check_password_hash(user.password_hash, "correct horse battery staple"))
                self.assertNotEqual(user.password_hash, "correct horse battery staple")
                self.assertTrue(user.profile_consent_at)
            dashboard = client.get("/dashboard")
            self.assertIn(b"Hello, Test.", dashboard.data)
            self.assertIn(b"Your account is ready.", dashboard.data)
            self.assertNotIn(b"demonstration", dashboard.data)
            duplicate_client = app.test_client()
            self.assertEqual(duplicate_client.post("/register", data={"full_name":"Other","email":"person@example.test","password":"long enough password","profile_consent":"yes"}).status_code, 200)
            client.post("/logout")
            bad = client.post("/login", data={"email":"person@example.test","password":"not correct"})
            self.assertEqual(bad.status_code, 200)
            self.assertIn(b"Email or password is incorrect", bad.data)
            good = client.post("/login", data={"email":"person@example.test","password":"correct horse battery staple"})
            self.assertEqual(good.status_code, 302)
            updated = client.post("/profile", data={"full_name":"Updated Person", "phone_number":"555-0101"})
            self.assertEqual(updated.status_code, 302)
            self.assertIn(b"Updated Person", client.get("/profile").data)

    def test_registration_requires_consent_and_strong_password(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            client = app.test_client()
            no_consent = client.post("/register", data={"full_name":"A Person", "email":"a@example.test", "password":"correct horse battery staple"})
            self.assertEqual(no_consent.status_code, 200)
            self.assertIn(b"Consent is required", no_consent.data)
            short_password = client.post("/register", data={"full_name":"A Person", "email":"a@example.test", "password":"short", "profile_consent":"yes"})
            self.assertIn(b"between 12 and 256", short_password.data)
            with app.app_context():
                self.assertEqual(db.session.scalar(select(db.func.count(User.user_id))), 0)

    def test_complaint_consent_history_and_email_draft(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            client = app.test_client()
            register(client)
            no_consent_data = complaint_form()
            no_consent_data.pop("complaint_consent")
            no_consent = client.post("/complaints/new", data=no_consent_data)
            self.assertEqual(no_consent.status_code, 200)
            self.assertIn(b"Consent is required before saving this complaint.", no_consent.data)
            self.assertNotIn(b"may be accessed by authorized CivicSense administrators", no_consent.data)
            self.assertNotIn(b"not automatically forwarded to any government department", no_consent.data)
            self.assertIn(b"Authorized CivicSense administrators may access it.", no_consent.data)
            self.assertIn(b"I consent to saving this complaint", no_consent.data)
            with app.app_context():
                self.assertEqual(db.session.scalar(select(db.func.count(Complaint.id))), 0)
            response = client.post("/complaints/new", data=complaint_form())
            self.assertEqual(response.status_code, 302)
            detail_url = response.headers["Location"]
            detail = client.get(detail_url)
            self.assertEqual(detail.status_code, 200)
            self.assertIn(b"CS-", detail.data)
            self.assertNotIn(b"CivicSense is not a government portal", detail.data)
            self.assertNotIn(b"may be accessed by authorized CivicSense administrators", detail.data)
            self.assertNotIn(b"has not been forwarded to a government department", detail.data)
            with app.app_context():
                complaint = db.session.scalar(select(Complaint))
                self.assertEqual(complaint.category, "sanitation")
                self.assertEqual(complaint.email_recipient, "sanitation@civicsense.example")
                self.assertEqual(complaint.email_routing_status, PREVIEW_STATUS)
                self.assertNotIn("No email has been sent", complaint.email_preview)
                self.assertNotIn("demonstration", complaint.email_preview)
                self.assertIn("Routing department: Sanitation", complaint.email_preview)
                self.assertIn(complaint.email_subject, complaint.email_preview)
                for value in (
                    "Test Person", "person@example.test", "555-0100",
                    complaint.complaint_id, "Sanitation", "Sanitation Department", "medium",
                    "North District", "Example City", "Parkside", "12 Sample Road",
                    "Near the park", complaint.complaint_description,
                    "72.0%", "66.0%", "61.0%",
                ):
                    with self.subTest(email_preview_value=value):
                        self.assertIn(value, complaint.email_preview)
                self.assertIsNotNone(complaint.consent_complaint_at)
            self.assertIn(b"sanitation@civicsense.example", detail.data)
            history = client.get("/history")
            self.assertIn(b"CS-", history.data)
            email = client.get(detail_url + "/email-preview")
            self.assertEqual(email.status_code, 200)
            self.assertIn(b"Department email preview", email.data)
            self.assertIn(b"<b>Status</b> Draft", email.data)
            self.assertIn(b"Copy preview text", email.data)
            self.assertIn(b"sanitation@civicsense.example", email.data)
            self.assertNotIn(b"No actual email", email.data)
            self.assertNotIn(b"DEMO ONLY", email.data)
            self.assertNotIn(b"NOT SENT", email.data)
            self.assertNotIn(b"Fictional recipient", email.data)
            self.assertNotIn(b"AI suggestions", email.data)
            self.assertNotIn(b"This fictional email preview is not sent or forwarded", email.data)
            self.assertNotIn(b"passwords, payment details", email.data)

    def test_saved_draft_copy_is_cleaned_without_changing_user_text_or_database(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            client = app.test_client()
            register(client)
            description = "Fictional Road has a broken lamp. Demo Only <script>alert(1)</script>"
            created = client.post("/complaints/new", data=complaint_form(description))
            self.assertEqual(created.status_code, 302)
            path = created.headers["Location"]
            with app.app_context():
                row = db.session.scalar(select(Complaint))
                old_status = "Email Prepared \u2013 Demo Only"
                old_body = row.email_preview.replace(
                    "USER DETAILS:\n",
                    "A complaint has been prepared for review through the CivicSense demonstration. "
                    "No email has been sent and no department has received this information.\n\nUSER DETAILS:\n",
                ).replace("- Routing department:", "- Demo routing department:")
                row.email_routing_status = old_status
                row.email_preview = old_body
                db.session.commit()
            for url in (path, path + "/email-preview"):
                page = client.get(url)
                self.assertEqual(page.status_code, 200)
                self.assertNotIn(old_status.encode(), page.data)
                self.assertIn(b"Draft", page.data)
                self.assertNotIn(b"CivicSense demonstration", page.data)
                self.assertNotIn(b"No email has been sent", page.data)
                self.assertNotIn(b"Demo routing department:", page.data)
                self.assertIn(b"Fictional Road has a broken lamp. Demo Only &lt;script&gt;", page.data)
                self.assertNotIn(b"<script>alert(1)</script>", page.data)
            self.assertIn(b"Routing department: Sanitation", page.data)
            with app.app_context():
                row = db.session.scalar(select(Complaint))
                self.assertEqual(row.email_preview, old_body)
                self.assertEqual(row.email_routing_status, old_status)

    def test_admin_status_history_records_actor_and_same_status_is_idempotent(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            admin = app.test_client()
            register(admin, "history-admin@example.test")
            created = admin.post("/complaints/new", data=complaint_form())
            complaint_id = created.headers["Location"].rsplit("/", 1)[-1]
            with app.app_context():
                user = db.session.scalar(select(User).where(User.email == "history-admin@example.test"))
                user.is_admin = True
                admin_id = user.user_id
                db.session.commit()

            reviewed = admin.post(f"/admin/complaint/{complaint_id}/status", data={"status": "Reviewed"})
            resolved = admin.post(f"/admin/complaint/{complaint_id}/status", data={"status": "Resolved"})
            unchanged = admin.post(f"/admin/complaint/{complaint_id}/status", data={"status": "Resolved"})
            self.assertEqual(reviewed.status_code, 302)
            self.assertEqual(resolved.status_code, 302)
            self.assertEqual(unchanged.status_code, 302)
            self.assertIn(b"no new history entry", admin.get(unchanged.headers["Location"]).data)
            with app.app_context():
                complaint = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
                events = db.session.scalars(
                    select(ComplaintStatusHistory)
                    .where(ComplaintStatusHistory.complaint_id == complaint_id)
                    .order_by(ComplaintStatusHistory.changed_at, ComplaintStatusHistory.history_id)
                ).all()
                self.assertEqual(complaint.complaint_status, "Resolved")
                self.assertEqual([event.new_status for event in events], ["Pending", "Reviewed", "Resolved"])
                self.assertEqual(events[0].event_type, "submitted")
                self.assertEqual(events[0].previous_status, None)
                self.assertEqual(events[1].previous_status, "Pending")
                self.assertEqual(events[2].previous_status, "Reviewed")
                self.assertEqual(events[1].admin_user_id, admin_id)
                self.assertEqual(events[2].admin_user_id, admin_id)
                self.assertEqual(events[1].actor_name, "Test Person")
                self.assertTrue(all(event.changed_at is not None for event in events))
                self.assertEqual(len(events), 3)
            detail = admin.get(f"/complaint/{complaint_id}")
            self.assertEqual(detail.status_code, 200)
            for value in (b"Status history", b"Pending", b"Reviewed", b"Resolved", b"Test Person"):
                self.assertIn(value, detail.data)

    def test_status_history_migration_backfills_once_and_downgrade_preserves_complaints(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            client = app.test_client()
            register(client, "migration-test@example.test")
            created = client.post("/complaints/new", data=complaint_form("The city bus has not stopped at our public shelter."))
            complaint_id = created.headers["Location"].rsplit("/", 1)[-1]
            with app.app_context():
                complaint = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
                complaint.complaint_status = "Reviewed"
                db.session.commit()
                ComplaintStatusHistory.__table__.drop(db.engine, checkfirst=True)
                self.assertFalse(inspect(db.engine).has_table("complaint_status_history"))
                command = app.test_cli_runner().invoke(args=["upgrade-complaint-status-history"])
                self.assertEqual(command.exit_code, 0, command.output)
                self.assertIn("baseline entry", command.output)
                with db.engine.begin() as connection:
                    upgrade_status_history(connection)
                events = db.session.scalars(
                    select(ComplaintStatusHistory).where(ComplaintStatusHistory.complaint_id == complaint_id)
                ).all()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].new_status, "Reviewed")
                self.assertEqual(events[0].previous_status, None)
                self.assertEqual(events[0].event_type, "baseline")
                self.assertEqual(events[0].actor_name, "Status at history activation")
                self.assertEqual(complaint.complaint_status, "Reviewed")
                inspector = inspect(db.engine)
                foreign_keys = {
                    tuple(item["constrained_columns"]): item
                    for item in inspector.get_foreign_keys("complaint_status_history")
                }
                self.assertEqual(set(foreign_keys), {("complaint_id",), ("admin_user_id",)})
                self.assertEqual(foreign_keys[("complaint_id",)]["referred_table"], "complaints")
                self.assertEqual(foreign_keys[("complaint_id",)]["options"].get("ondelete"), "CASCADE")
                self.assertEqual(foreign_keys[("admin_user_id",)]["referred_table"], "users")
                self.assertEqual(foreign_keys[("admin_user_id",)]["options"].get("ondelete"), "SET NULL")
                index_names = {item["name"] for item in inspector.get_indexes("complaint_status_history")}
                self.assertIn("ix_complaint_status_history_complaint_changed", index_names)
                self.assertIn("ix_complaint_status_history_complaint_id", index_names)
                self.assertIn("ix_complaint_status_history_admin_user_id", index_names)
                with db.engine.begin() as connection:
                    downgrade_status_history(connection)
                self.assertIsNotNone(db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id)))

    def test_status_history_migration_failure_preserves_status_and_can_retry(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            client = app.test_client()
            register(client, "migration-rollback@example.test")
            created = client.post("/complaints/new", data=complaint_form())
            complaint_id = created.headers["Location"].rsplit("/", 1)[-1]
            with app.app_context():
                ComplaintStatusHistory.__table__.drop(db.engine, checkfirst=True)
                app.extensions["complaint_status_history_ready"] = False

            from migrations.complaint_status_history import upgrade as real_upgrade

            def create_then_fail(connection):
                real_upgrade(connection)
                raise RuntimeError("synthetic migration rollback check")

            with patch("migrations.complaint_status_history.upgrade", side_effect=create_then_fail):
                result = app.test_cli_runner().invoke(args=["upgrade-complaint-status-history"])
            self.assertNotEqual(result.exit_code, 0)
            with app.app_context():
                complaint = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
                self.assertIsNotNone(complaint)
                self.assertEqual(complaint.complaint_status, "Pending")

            # SQLite's legacy transaction mode can leave CREATE TABLE behind
            # after a failed transaction. A retry must safely complete the
            # additive migration and preserve the complaint's current status.
            retry = app.test_cli_runner().invoke(args=["upgrade-complaint-status-history"])
            self.assertEqual(retry.exit_code, 0, retry.output)
            with app.app_context():
                self.assertTrue(inspect(db.engine).has_table("complaint_status_history"))
                events = db.session.scalars(
                    select(ComplaintStatusHistory).where(ComplaintStatusHistory.complaint_id == complaint_id)
                ).all()
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].new_status, "Pending")
                complaint = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
                self.assertEqual(complaint.complaint_status, "Pending")

    def test_admin_status_route_requires_history_schema_and_does_not_update_without_it(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            admin = app.test_client()
            register(admin, "missing-history-admin@example.test")
            created = admin.post("/complaints/new", data=complaint_form())
            complaint_id = created.headers["Location"].rsplit("/", 1)[-1]
            with app.app_context():
                user = db.session.scalar(select(User).where(User.email == "missing-history-admin@example.test"))
                user.is_admin = True
                db.session.commit()
                ComplaintStatusHistory.__table__.drop(db.engine, checkfirst=True)
                app.extensions["complaint_status_history_ready"] = False
            response = admin.post(f"/admin/complaint/{complaint_id}/status", data={"status": "Reviewed"})
            self.assertEqual(response.status_code, 302)
            self.assertIn(b"No change was made", admin.get(response.headers["Location"]).data)
            with app.app_context():
                complaint = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
                self.assertEqual(complaint.complaint_status, "Pending")

    def test_status_update_failure_rolls_back_complaint_and_history_together(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            admin = app.test_client()
            register(admin, "atomic-history-admin@example.test")
            created = admin.post("/complaints/new", data=complaint_form())
            complaint_id = created.headers["Location"].rsplit("/", 1)[-1]
            with app.app_context():
                user = db.session.scalar(select(User).where(User.email == "atomic-history-admin@example.test"))
                user.is_admin = True
                db.session.commit()
            with patch.object(db.session, "commit", side_effect=SQLAlchemyError("private test detail")):
                failed = admin.post(f"/admin/complaint/{complaint_id}/status", data={"status": "Reviewed"})
            self.assertEqual(failed.status_code, 302)
            page = admin.get(failed.headers["Location"])
            self.assertIn(b"could not be confirmed", page.data)
            with app.app_context():
                complaint = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
                events = db.session.scalars(
                    select(ComplaintStatusHistory).where(ComplaintStatusHistory.complaint_id == complaint_id)
                ).all()
                self.assertEqual(complaint.complaint_status, "Pending")
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].new_status, "Pending")

    def test_user_history_and_complaint_detail_are_owner_scoped(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            owner = app.test_client()
            register(owner, "owner@example.test")
            response = owner.post("/complaints/new", data=complaint_form())
            complaint_url = response.headers["Location"]
            other = app.test_client()
            register(other, "other@example.test")
            self.assertEqual(other.get(complaint_url).status_code, 404)
            self.assertNotIn(b"CS-", other.get("/history").data)
            self.assertEqual(other.get(complaint_url + "/email-preview").status_code, 404)
            owner.post("/logout")
            self.assertEqual(owner.get(complaint_url).status_code, 302)

    def test_sqlalchemy_file_storage_persists_across_app_restarts(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            sqlite_path = (Path(directory) / "persistent.sqlite").as_posix()
            uri = f"sqlite:///{sqlite_path}"
            app1 = create_app(
                {"TESTING":True, "SECRET_KEY":"persistent-test-secret-key-long-enough-32", "SQLALCHEMY_DATABASE_URI":uri, "WTF_CSRF_ENABLED":False},
                classifier=StubClassifier(),
            )
            client1 = app1.test_client()
            register(client1, "persist@example.test")
            complaint_response = client1.post("/complaints/new", data=complaint_form())
            self.assertEqual(complaint_response.status_code, 302)
            complaint_id = complaint_response.headers["Location"].split("/")[-1]
            with app1.app_context():
                db.session.remove()
                db.engine.dispose()

            app2 = create_app(
                {"TESTING":True, "SECRET_KEY":"persistent-test-secret-key-long-enough-32", "SQLALCHEMY_DATABASE_URI":uri, "WTF_CSRF_ENABLED":False},
                classifier=StubClassifier(),
            )
            client2 = app2.test_client()
            login_response = client2.post("/login", data={"email":"persist@example.test", "password":"correct horse battery staple"})
            self.assertEqual(login_response.status_code, 302)
            history = client2.get("/history")
            self.assertIn(complaint_id.encode(), history.data)
            with app2.app_context():
                db.session.remove()
                db.engine.dispose()

    def test_all_ten_fictional_department_routes(self):
        self.assertEqual(len(DEPARTMENT_EMAILS), 10)
        self.assertEqual(len(set(DEPARTMENT_EMAILS.values())), 10)
        self.assertTrue(all(address.endswith(".example") for address in DEPARTMENT_EMAILS.values()))
        categories = {
            "water_supply": "Water Supply", "sanitation": "Sanitation", "roads": "Roads",
            "electricity": "Electricity", "street_lighting": "Street Lighting",
            "transport": "Public Transport", "drainage": "Drainage", "irrigation": "Irrigation",
            "pollution": "Pollution Control", "certificates": "General Complaints",
        }
        seen = set()
        for category, department in categories.items():
            with self.subTest(category=category):
                route = route_for_category(category, [category])
                self.assertEqual(route["department"], department)
                self.assertEqual(route["recipient"], DEPARTMENT_EMAILS[department])
                seen.add(route["recipient"])
        self.assertEqual(seen, set(DEPARTMENT_EMAILS.values()))
        self.assertIsNone(route_for_category("private_banking", ["sanitation", "roads"]))

    def test_out_of_scope_complaint_is_not_stored_or_routed(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory, classifier=StubClassifier(accepted=False))
            client = app.test_client()
            register(client)
            result = client.post("/complaints/new", data=complaint_form("I cannot access my private bank mobile app."))
            self.assertEqual(result.status_code, 200)
            self.assertIn(b"outside supported civic services", result.data)
            with app.app_context():
                self.assertEqual(db.session.scalar(select(db.func.count(Complaint.id))), 0)

    def test_image_is_reencoded_and_owner_protected(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            client = app.test_client()
            register(client)
            png = io.BytesIO()
            Image.new("RGB", (10, 10), "red").save(png, "PNG")
            png.seek(0)
            response = client.post("/complaints/new", data={**complaint_form(), "photo": (png, "issue.png")}, content_type="multipart/form-data")
            self.assertEqual(response.status_code, 302)
            complaint_id = response.headers["Location"].split("/")[-1]
            image_response = client.get(f"/complaint/{complaint_id}/photo")
            self.assertEqual(image_response.status_code, 200)
            self.assertEqual(image_response.mimetype, "image/jpeg")
            with Image.open(io.BytesIO(image_response.data)) as image:
                self.assertEqual(image.format, "JPEG")
                self.assertFalse(image.getexif())

    def test_admin_permissions_status_update_and_deletion_queue(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            regular = app.test_client()
            register(regular, "regular@example.test")
            regular.post("/complaints/new", data=complaint_form())
            self.assertEqual(regular.get("/admin").status_code, 403)
            self.assertEqual(regular.get("/api/dashboard-stats").status_code, 403)
            with app.app_context():
                user = db.session.scalar(select(User).where(User.email == "regular@example.test"))
                user.is_admin = True
                db.session.commit()
                complaint_id = db.session.scalar(select(Complaint.complaint_id))
            regular.post("/logout")
            self.assertEqual(regular.post("/login", data={"email":"regular@example.test", "password":"correct horse battery staple"}).status_code, 302)
            self.assertEqual(regular.get("/admin").status_code, 200)
            self.assertEqual(regular.get("/api/dashboard-stats").json["total"], 1)
            invalid_update = regular.post(f"/admin/complaint/{complaint_id}/status", data={"status":"Removed"})
            self.assertEqual(invalid_update.status_code, 400)
            update = regular.post(f"/admin/complaint/{complaint_id}/status", data={"status":"Reviewed"})
            self.assertEqual(update.status_code, 302)
            self.assertIn(b"Reviewed", regular.get("/admin").data)
            resolved = regular.post(f"/admin/complaint/{complaint_id}/status", data={"status":"Resolved"})
            self.assertEqual(resolved.status_code, 302)
            with app.app_context():
                saved_complaint = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
                self.assertEqual(saved_complaint.complaint_status, "Resolved")
            self.assertIn(b"Resolved", regular.get("/admin").data)
            # A separate user can request deletion; an admin can remove it.
            other = app.test_client()
            register(other, "delete-me@example.test")
            other.post("/complaints/new", data=complaint_form("The water supply has stopped for several days."))
            deletion = other.post("/account/delete-request")
            self.assertEqual(deletion.status_code, 302)
            queue = regular.get("/admin/deletion-requests")
            self.assertIn(b"delete-me@example.test", queue.data)
            with app.app_context():
                delete_user = db.session.scalar(select(User).where(User.email == "delete-me@example.test"))
                delete_id = delete_user.user_id
            removed = regular.post(f"/admin/user/{delete_id}/delete", data={"confirm_delete":"yes"})
            self.assertEqual(removed.status_code, 302)
            with app.app_context():
                self.assertIsNone(db.session.get(User, delete_id))
                self.assertEqual(db.session.scalar(select(db.func.count(Complaint.id)).where(Complaint.user_id == delete_id)), 0)

    def test_admin_category_department_and_urgency_filters_can_be_combined(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            classifier = StubClassifier(category="sanitation", urgency="medium")
            app = create_test_app(directory, classifier=classifier)
            admin = app.test_client()
            register(admin, "filter-admin@example.test")

            classifier.category, classifier.urgency = "electricity", "high"
            electricity_response = admin.post("/complaints/new", data=complaint_form("Power has been out in our neighborhood since last evening."))
            classifier.category, classifier.urgency = "transport", "low"
            transport_response = admin.post("/complaints/new", data=complaint_form("Government buses keep skipping the scheduled stops on our route."))
            classifier.category, classifier.urgency = "sanitation", "medium"
            sanitation_response = admin.post("/complaints/new", data=complaint_form())
            complaint_ids = {
                "electricity": electricity_response.headers["Location"].rsplit("/", 1)[-1],
                "transport": transport_response.headers["Location"].rsplit("/", 1)[-1],
                "sanitation": sanitation_response.headers["Location"].rsplit("/", 1)[-1],
            }
            with app.app_context():
                user = db.session.scalar(select(User).where(User.email == "filter-admin@example.test"))
                user.is_admin = True
                db.session.commit()
            admin.post("/logout")
            admin.post("/login", data={"email":"filter-admin@example.test", "password":"correct horse battery staple"})

            cases = (
                ("category=electricity", "electricity"),
                ("department=Transport+Department", "transport"),
                ("urgency=high", "electricity"),
                ("category=electricity&department=Electricity+Department&urgency=high", "electricity"),
            )
            for query, expected in cases:
                with self.subTest(query=query):
                    response = admin.get(f"/admin?{query}")
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(complaint_ids[expected].encode(), response.data)
                    for other in set(complaint_ids) - {expected}:
                        self.assertNotIn(complaint_ids[other].encode(), response.data)

            filtered_admin_page = admin.get("/admin?category=electricity&department=Electricity+Department&urgency=high")
            self.assertIn(b"value=\"electricity\" selected", filtered_admin_page.data)
            update = admin.post(
                f"/admin/complaint/{complaint_ids['electricity']}/status?category=electricity&department=Electricity+Department&urgency=high",
                data={"status":"Reviewed"},
            )
            self.assertEqual(update.status_code, 302)
            self.assertIn("category=electricity", update.headers["Location"])
            self.assertIn("department=Electricity+Department", update.headers["Location"])
            self.assertIn("urgency=high", update.headers["Location"])
            self.assertIn(complaint_ids["electricity"].encode(), admin.get(update.headers["Location"]).data)

    def test_admin_status_and_date_filters_search_pagination_and_department_counts(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            admin = app.test_client()
            register(admin, "pagination-admin@example.test")
            complaint_ids = []
            for index in range(27):
                response = admin.post(
                    "/complaints/new",
                    data=complaint_form(f"Demo complaint record number {index:02d} about missed sanitation collection."),
                )
                self.assertEqual(response.status_code, 302)
                complaint_ids.append(response.headers["Location"].rsplit("/", 1)[-1])
            with app.app_context():
                user = db.session.scalar(select(User).where(User.email == "pagination-admin@example.test"))
                user.is_admin = True
                selected = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_ids[0]))
                selected.complaint_status = "Resolved"
                db.session.commit()

            first_page = admin.get("/admin")
            self.assertEqual(first_page.status_code, 200)
            self.assertIn(b"Records by department", first_page.data)
            self.assertIn(b"class=\"admin-record-table\"", first_page.data)
            self.assertIn(b"data-label=\"Update status\"", first_page.data)
            self.assertIn(b"status-legend", first_page.data)
            style = (ROOT / "static" / "css" / "style.css").read_text(encoding="utf-8")
            self.assertIn("@media(max-width:700px)", style)
            self.assertIn("grid-template-columns:1fr", style)
            self.assertIn(b"Sanitation Department", first_page.data)
            self.assertIn(b"27 matches", first_page.data)
            self.assertIn(b"data-confirm-delete", first_page.data)
            self.assertIn(b'name="confirm_delete" value="yes" required', first_page.data)
            self.assertEqual(first_page.data.count(b"<tr>"), 26)  # header plus 25 rows
            second_page = admin.get("/admin?page=2")
            self.assertIn(b"Page 2 of 2", second_page.data)
            self.assertEqual(second_page.data.count(b"<tr>"), 3)  # header plus 2 rows

            today = __import__("datetime").date.today().isoformat()
            filtered = admin.get(f"/admin?status=Resolved&date_from={today}&date_to={today}")
            self.assertEqual(filtered.status_code, 200)
            self.assertIn(complaint_ids[0].encode(), filtered.data)
            self.assertIn(b'value="Resolved" selected', filtered.data)
            self.assertIn(f'value="{today}"'.encode(), filtered.data)
            searched = admin.get("/admin?q=record%20number%2000")
            self.assertIn(complaint_ids[0].encode(), searched.data)
            self.assertIn(b"1 match", searched.data)

    def test_admin_complaint_delete_is_confirmed_authorized_and_scoped(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            admin = app.test_client()
            register(admin, "complaint-delete-admin@example.test")
            first = admin.post("/complaints/new", data=complaint_form("First fictional complaint for deletion isolation."))
            second = admin.post("/complaints/new", data=complaint_form("Second fictional complaint that must remain saved."))
            first_id = first.headers["Location"].rsplit("/", 1)[-1]
            second_id = second.headers["Location"].rsplit("/", 1)[-1]
            with app.app_context():
                user = db.session.scalar(select(User).where(User.email == "complaint-delete-admin@example.test"))
                user.is_admin = True
                db.session.commit()

            ordinary = app.test_client()
            register(ordinary, "ordinary-delete-user@example.test")
            forbidden = ordinary.post(f"/admin/complaint/{first_id}/delete", data={"confirm_delete": "yes"})
            self.assertEqual(forbidden.status_code, 403)
            missing_confirmation = admin.post(f"/admin/complaint/{first_id}/delete")
            self.assertEqual(missing_confirmation.status_code, 400)
            with patch.object(db.session, "commit", side_effect=SQLAlchemyError("private delete test detail")):
                failed_delete = admin.post(
                    f"/admin/complaint/{second_id}/delete",
                    data={"confirm_delete": "yes"},
                )
            self.assertEqual(failed_delete.status_code, 302)
            self.assertIn(b"deletion could not be confirmed", admin.get(failed_delete.headers["Location"]).data)
            with app.app_context():
                self.assertIsNotNone(db.session.scalar(select(Complaint).where(Complaint.complaint_id == second_id)))
            removed = admin.post(
                f"/admin/complaint/{first_id}/delete?status=Pending&page=1",
                data={"confirm_delete": "yes"},
            )
            self.assertEqual(removed.status_code, 302)
            self.assertIn("status=Pending", removed.headers["Location"])
            with app.app_context():
                self.assertIsNone(db.session.scalar(select(Complaint).where(Complaint.complaint_id == first_id)))
                self.assertIsNotNone(db.session.scalar(select(Complaint).where(Complaint.complaint_id == second_id)))

    def test_admin_status_commit_failure_rolls_back_and_reports_uncertainty(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            admin = app.test_client()
            register(admin, "status-error-admin@example.test")
            response = admin.post("/complaints/new", data=complaint_form())
            complaint_id = response.headers["Location"].rsplit("/", 1)[-1]
            with app.app_context():
                user = db.session.scalar(select(User).where(User.email == "status-error-admin@example.test"))
                user.is_admin = True
                db.session.commit()

            with patch.object(db.session, "commit", side_effect=SQLAlchemyError("private test detail")):
                failed = admin.post(f"/admin/complaint/{complaint_id}/status", data={"status": "Reviewed"})
            self.assertEqual(failed.status_code, 302)
            page = admin.get(failed.headers["Location"])
            self.assertIn(b"could not be confirmed", page.data)
            with app.app_context():
                saved = db.session.scalar(select(Complaint).where(Complaint.complaint_id == complaint_id))
                self.assertEqual(saved.complaint_status, "Pending")

    def test_csrf_rejects_missing_and_invalid_tokens_and_accepts_valid_form_token(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory, csrf=True)
            client = app.test_client()
            missing = client.post("/submit", data={"complaint_text":"Garbage has not been collected."})
            self.assertEqual(missing.status_code, 400)
            bad = client.post("/submit", data={"csrf_token":"invalid", "complaint_text":"Garbage has not been collected."})
            self.assertEqual(bad.status_code, 400)
            page = client.get("/")
            match = re.search(rb'name="csrf_token" value="([^"]+)"', page.data)
            self.assertIsNotNone(match)
            good = client.post("/submit", data={"csrf_token":match.group(1).decode(), "complaint_text":"Garbage has not been collected."})
            self.assertEqual(good.status_code, 200)
            registration_without_token = client.post("/register", data={"full_name":"A Person", "email":"csrf@example.test", "password":"correct horse battery staple", "profile_consent":"yes"})
            self.assertEqual(registration_without_token.status_code, 400)
            for path, data in (
                ("/login", {"email":"csrf@example.test", "password":"correct horse battery staple"}),
                ("/profile", {"full_name":"A Person"}),
                ("/logout", {}),
                ("/complaints/new", complaint_form()),
                ("/account/delete-request", {}),
                ("/admin/complaint/CS-TEST/status", {"status":"Resolved"}),
                ("/admin/complaint/CS-TEST/delete", {"confirm_delete":"yes"}),
                ("/admin/user/00000000-0000-0000-0000-000000000000/delete", {"confirm_delete":"yes"}),
            ):
                with self.subTest(path=path):
                    self.assertEqual(client.post(path, data=data).status_code, 400)

    def test_hosted_mode_without_persistent_postgres_or_secret_keeps_accounts_disabled(self):
        with patch.dict(os.environ, {"RENDER":"true"}, clear=True):
            app = create_app({"TESTING":True}, classifier=StubClassifier())
            self.assertFalse(app.extensions["accounts_enabled"])
            self.assertFalse(app.extensions["persistent_storage_ready"])
            self.assertEqual(app.config["SQLALCHEMY_DATABASE_URI"], "sqlite:///:memory:")
            self.assertEqual(app.test_client().get("/register").status_code, 503)
            health = app.test_client().get("/health")
            self.assertEqual(health.status_code, 200)
            self.assertFalse(health.json["accounts_enabled"])
            self.assertFalse(health.json["persistent_storage_ready"])

    def test_create_all_does_not_create_the_history_schema_implicitly(self):
        app = create_app(
            {
                "TESTING": True,
                "SECRET_KEY": "explicit-migration-test-secret-is-long-enough",
                "SQLALCHEMY_DATABASE_URI": "sqlite://",
            },
            classifier=StubClassifier(),
        )
        with app.app_context():
            self.assertFalse(inspect(db.engine).has_table("complaint_status_history"))
            self.assertFalse(app.extensions["complaint_status_history_ready"])
            db.session.remove()
            for engine in db.engines.values():
                engine.dispose()

    def test_postgres_url_is_normalized_and_explicit_configuration_enables_accounts(self):
        postgres_url = "postgresql://civic:secret@db.example.test:5432/civicsense"
        secret = "a-long-test-only-secret-key-value-that-is-not-real"
        with tempfile.TemporaryDirectory(dir=ROOT / "tests"), patch.dict(os.environ, {"RENDER":"true", "DATABASE_URL":postgres_url, "SECRET_KEY":secret}, clear=True), patch.object(db.metadata, "create_all"):
            app = create_app({"TESTING":True}, classifier=StubClassifier())
            _TEST_APPS.append(app)
            self.assertTrue(app.extensions["accounts_enabled"])
            self.assertEqual(app.config["SQLALCHEMY_DATABASE_URI"], "postgresql+psycopg://civic:secret@db.example.test:5432/civicsense")
            self.assertTrue(app.config["SESSION_COOKIE_SECURE"])
            page = app.test_client().get("/")
            self.assertIn("Secure", page.headers["Set-Cookie"])
            self.assertIn("HttpOnly", page.headers["Set-Cookie"])
            self.assertIn("SameSite=Lax", page.headers["Set-Cookie"])
            self.assertIn("Strict-Transport-Security", page.headers)

    def test_health_endpoint_reports_model_and_storage_state(self):
        with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
            app = create_test_app(directory)
            response = app.test_client().get("/health")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json, {"status":"ok", "model_ready":True, "accounts_enabled":True, "persistent_storage_ready":True})


if __name__ == "__main__":
    unittest.main()
