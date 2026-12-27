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


if __name__ == "__main__":
    unittest.main()
