from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import dashboard_server as dashboard


MINIMAL_CONFIG = """[run]
since_hours = 24
top_n = 10
data_dir = "data_test"
report_dir = "reports_test"

[[topics]]
name = "test-field"
enabled = true
categories = ["physics.chem-ph"]
include_keywords = ["density functional theory"]
exclude_keywords = []
min_keyword_matches = 1
"""


class DashboardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.original_base = dashboard.BASE_DIR

    def tearDown(self) -> None:
        dashboard.BASE_DIR = self.original_base

    def test_feedback_endpoint_state(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            dashboard.BASE_DIR = Path(raw_dir)
            result = dashboard.update_feedback({"arxiv_id": "2607.01234", "feedback": "read"})
            self.assertEqual("read", result["feedback"])
            stored = json.loads((Path(raw_dir) / ".arxiv-watcher" / "feedback.json").read_text())
            self.assertEqual("read", stored["2607.01234"])

    def test_schedule_includes_codex_skill_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            dashboard.BASE_DIR = Path(raw_dir)
            (dashboard.BASE_DIR / "config.test.toml").write_text(MINIMAL_CONFIG, encoding="utf-8")
            result = dashboard.generate_launchd_plist(
                {"config": "config.test.toml", "hour": 10, "minute": 0, "since_hours": 24, "top_n": 10}
            )
            self.assertIn("$arxiv-paper-radar", result["codex_prompt"])
            self.assertIn("config.test.toml", result["codex_prompt"])
            self.assertTrue(Path(result["plist_path"]).exists())

    def test_report_links_open_in_new_tab(self) -> None:
        rendered = dashboard.markdown_report_to_html("Link: https://arxiv.org/abs/2607.01234")
        self.assertIn('target="_blank"', rendered)
        self.assertIn('rel="noreferrer"', rendered)

    def test_repo_marketplace_points_to_root_plugin(self) -> None:
        repo_root = Path(__file__).resolve().parents[1]
        payload = json.loads((repo_root / ".agents" / "plugins" / "marketplace.json").read_text())
        entry = payload["plugins"][0]
        self.assertEqual("arxiv-watcher", entry["name"])
        self.assertEqual("url", entry["source"]["source"])
        self.assertEqual("AVAILABLE", entry["policy"]["installation"])


if __name__ == "__main__":
    unittest.main()
