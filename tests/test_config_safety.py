"""Guard the public deployment manifest against embedded database secrets."""

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class ConfigurationSafetyTests(unittest.TestCase):
    def test_render_secret_settings_are_unsynchronized_and_not_hardcoded(self):
        manifest = (ROOT / "render.yaml").read_text(encoding="utf-8")
        for name in ("DATABASE_URL", "SECRET_KEY"):
            pattern = rf"- key: {name}\s+sync: false"
            self.assertRegex(manifest, pattern)
            self.assertEqual(manifest.count(f"- key: {name}"), 1)
        self.assertNotRegex(manifest, r"(?i)postgres(?:ql)?(?:\+psycopg)?://[^\s\"']+:[^\s\"']+@")
        self.assertNotRegex(manifest, r"(?i)(?:secret_key|database_url)\s*[:=]\s*['\"][^'\"]{12,}")

    def test_app_reads_connection_and_secret_from_environment(self):
        source = (ROOT / "app.py").read_text(encoding="utf-8")
        self.assertIn('os.environ.get("DATABASE_URL")', source)
        self.assertIn('os.environ.get("SECRET_KEY")', source)

    def test_database_diagnostic_token_is_environment_only(self):
        source = (ROOT / "app.py").read_text(encoding="utf-8")
        manifest = (ROOT / "render.yaml").read_text(encoding="utf-8")
        self.assertIn('os.environ.get("DB_DIAGNOSTIC_TOKEN", "")', source)
        self.assertIn('request.headers.get("X-DB-Diagnostic-Token", "")', source)
        self.assertIn("secrets.compare_digest(", source)
        self.assertNotIn("DB_DIAGNOSTIC_TOKEN", manifest)

    def test_complaint_privacy_copy_discloses_authorized_admin_access(self):
        form = (ROOT / "templates" / "complaint_form.html").read_text(encoding="utf-8")
        detail = (ROOT / "templates" / "complaint_detail.html").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        for content in (form, detail, readme):
            with self.subTest(content=content[:40]):
                self.assertIn("authorized CivicSense administrators", content)
                self.assertNotIn("private to your account", content.lower())
                self.assertNotIn("private account", content.lower())
        self.assertIn("not automatically forwarded to any government department", form)
        self.assertIn("has not been forwarded to a government department", detail)
        self.assertIn("It is not automatically forwarded to a government department.", readme)


if __name__ == "__main__":
    unittest.main()
