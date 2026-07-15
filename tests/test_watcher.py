from __future__ import annotations

import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import arxiv_watcher as watcher


def make_paper() -> watcher.Paper:
    now = dt.datetime.now(dt.timezone.utc)
    return watcher.Paper(
        arxiv_id="2607.01234",
        versioned_id="2607.01234v1",
        title="A transferable orbital-free density functional",
        abstract="We introduce an orbital-free DFT kinetic energy functional and test transferability.",
        authors=["A. Researcher", "B. Scientist"],
        categories=["physics.chem-ph", "cond-mat.mtrl-sci"],
        primary_category="physics.chem-ph",
        published=now - dt.timedelta(hours=3),
        updated=now - dt.timedelta(hours=3),
        abs_url="https://arxiv.org/abs/2607.01234",
        pdf_url="https://arxiv.org/pdf/2607.01234",
        topics=["ofdft"],
        keyword_matches=["orbital-free density functional", "kinetic energy functional"],
    )


def valid_review() -> dict[str, object]:
    return {
        "arxiv_id": "2607.01234",
        "review_mode": "full_text",
        "confidence": "medium",
        "verdict": "read",
        "paper_type": "method",
        "scores": {
            "relevance": 90,
            "evidence": 80,
            "novelty": 70,
            "impact": 60,
            "reproducibility": 50,
            "author_prior": 40,
            "early_signal": 30,
        },
        "contribution": "Introduces a transferable kinetic-energy functional.",
        "evidence_summary": "Tests several systems against reference calculations.",
        "novelty_comparison": "Extends recent nonlocal functionals with a new constraint.",
        "recommendation_reasons": ["Directly relevant to OFDFT."],
        "concerns": ["Strongly correlated systems are not tested."],
        "summary": "A focused method paper with promising transferability results.",
    }


class ScoringTests(unittest.TestCase):
    def test_title_matches_raise_keyword_relevance(self) -> None:
        paper = make_paper()
        score = watcher.calculate_keyword_relevance(paper)
        self.assertGreaterEqual(score, 70)
        self.assertLessEqual(score, 100)

    def test_author_prior_is_not_inflated_by_team_size(self) -> None:
        paper = make_paper()
        paper.author_metrics = [
            {"cited_by_count": 1000},
            {"cited_by_count": 800},
        ]
        baseline = watcher.calculate_author_prior(paper)
        paper.author_metrics.extend({"cited_by_count": 1} for _ in range(20))
        self.assertEqual(baseline, watcher.calculate_author_prior(paper))

    def test_unresolved_author_prior_is_neutral(self) -> None:
        paper = make_paper()
        paper.author_metrics = [{"cited_by_count": 0}, {"cited_by_count": 0}]
        self.assertEqual(50.0, watcher.calculate_author_prior(paper))

    def test_review_overall_is_computed_from_fixed_weights(self) -> None:
        normalized = watcher.validate_review(valid_review(), "2607.01234")
        expected = 90 * 0.30 + 80 * 0.20 + 70 * 0.15 + 60 * 0.15 + 50 * 0.10 + 40 * 0.05 + 30 * 0.05
        self.assertEqual(expected, normalized["scores"]["overall"])

    def test_invalid_review_score_is_rejected(self) -> None:
        payload = valid_review()
        payload["scores"]["evidence"] = 101  # type: ignore[index]
        with self.assertRaises(ValueError):
            watcher.validate_review(payload, "2607.01234")

    def test_packet_parser_accepts_candidate_window(self) -> None:
        args = watcher.make_parser().parse_args(
            ["packet", "2607.01234", "--since-hours", "168"]
        )
        self.assertEqual(168, args.since_hours)

    def test_topic_annotation_restores_candidate_keyword_score(self) -> None:
        paper = make_paper()
        paper.topics = []
        paper.keyword_matches = []
        topic = watcher.Topic(
            name="ofdft",
            enabled=True,
            categories=["physics.chem-ph"],
            include_keywords=["orbital-free density functional"],
            exclude_keywords=[],
            min_keyword_matches=1,
        )
        self.assertTrue(watcher.annotate_topic_matches(paper, [topic]))
        self.assertEqual(["ofdft"], paper.topics)
        self.assertGreaterEqual(watcher.calculate_keyword_relevance(paper), 70)


class StateTests(unittest.TestCase):
    def test_html_fallback_runs_when_pdf_is_not_available(self) -> None:
        paper = make_paper()
        html_text = "full paper text " * 200
        with tempfile.TemporaryDirectory() as raw_dir:
            with mock.patch.object(watcher, "download_pdf", side_effect=OSError("PDF not ready")):
                with mock.patch.object(
                    watcher,
                    "fetch_arxiv_html_text",
                    return_value=(html_text, "arxiv-html"),
                ):
                    text, extractor = watcher.extract_paper_text(paper, Path(raw_dir))
        self.assertEqual(html_text, text)
        self.assertEqual("arxiv-html", extractor)

    def test_usable_packet_detection_prevents_empty_overwrite(self) -> None:
        packet = "# Review packet\n\n## Full text\n\n" + ("evidence " * 300)
        self.assertTrue(watcher.has_usable_packet_text(packet))
        self.assertFalse(
            watcher.has_usable_packet_text(
                "# Review packet\n\n## Full text\n\n[Full text extraction failed. Review as abstract_only and lower confidence.]"
            )
        )

    def test_review_and_feedback_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as raw_dir:
            base_dir = Path(raw_dir)
            path = watcher.save_review(base_dir, valid_review(), "2607.01234")
            self.assertTrue(path.exists())
            self.assertEqual("read", watcher.load_review(base_dir, "2607.01234")["verdict"])

            watcher.save_feedback(base_dir, "2607.01234", "saved")
            self.assertEqual("saved", watcher.load_feedback(base_dir)["2607.01234"])
            watcher.save_feedback(base_dir, "2607.01234", "unread")
            self.assertNotIn("2607.01234", watcher.load_feedback(base_dir))

    def test_agent_report_contains_explainable_fields(self) -> None:
        paper = watcher.paper_as_dict(make_paper())
        paper["review"] = watcher.validate_review(valid_review())
        report = watcher.render_agent_report([paper], "config.ofdft.toml", 24, 4, 1)
        self.assertIn("Reading priority", report)
        self.assertIn("Verdict / confidence", report)
        self.assertIn("Concerns", report)

    def test_candidate_payload_is_json_serializable(self) -> None:
        paper = make_paper()
        watcher.score_metadata_candidate(paper, 24)
        json.dumps(watcher.paper_as_dict(paper), ensure_ascii=False)


if __name__ == "__main__":
    unittest.main()
