import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from job_search.core import Job
from job_search.publication import PublicationSizeError
from job_search.report import report_section, write_reports


class ReportTests(unittest.TestCase):
    def test_public_job_urls_strip_credentials_and_keep_sanitized_outcomes(self):
        sentinel = "SENTINEL_SECRET_VALUE"
        job = Job(
            "1", "Aggregator", "Example", "Operations Analyst", "India", "Remote",
            "Operations role", f"https://example.test/jobs/1?token={sentinel}&ref=public",
            original_source_url=f"https://example.test/jobs/1?api_key={sentinel}",
            canonical_employer_url=f"https://careers.example.test/1?auth={sentinel}",
            verification_reason="http_blocked", canonical_resolution_status="canonical_destination_unresolved",
        )
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([], [job], [], output)
            combined = (output / "latest.md").read_text(encoding="utf-8") + (output / "jobs.json").read_text(encoding="utf-8") + (output / "jobs.csv").read_text(encoding="utf-8-sig")
            payload = json.loads((output / "jobs.json").read_text(encoding="utf-8"))
        self.assertNotIn(sentinel, combined)
        self.assertEqual(payload["review_queue"][0]["verification_reason"], "http_blocked")

    def test_public_reports_do_not_repeat_unsanitized_diagnostic_text(self):
        sentinel = "SENTINEL_SECRET_VALUE"
        diagnostics = [{"source_id":"example","status":"http_failure","attempted":True,"jobs_returned":0,"reason":f"https://example.test/?token={sentinel}"}]
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([], [], [f"request failed: {sentinel}"], output, source_diagnostics=diagnostics)
            combined = (output / "latest.md").read_text(encoding="utf-8") + (output / "jobs.json").read_text(encoding="utf-8")
        self.assertNotIn(sentinel, combined)

    def test_unknown_verification_reason_is_replaced_with_sanitized_class(self):
        sentinel = "SENTINEL_PRIVATE_EXCEPTION_TEXT"
        job = Job("1", "test", "Example", "Analyst", "India", "", "Role", "https://example.test", verification_reason=sentinel)
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([], [job], [], output)
            payload = json.loads((output / "jobs.json").read_text(encoding="utf-8"))
            combined = (output / "latest.md").read_text(encoding="utf-8") + json.dumps(payload)
        self.assertNotIn(sentinel, combined)
        self.assertEqual(payload["review_queue"][0]["verification_reason"], "other_sanitized_failure")
    def test_assessed_fit_is_shown_with_raw_score_cap_and_categories(self):
        assessed = Job(
            "fit-1", "test", "Example", "Data Operations Analyst", "India", "Remote",
            "Detailed role", "https://example.test/fit", active_status="active",
            actual_hiring_fit=49, actual_hiring_fit_status="assessed",
            actual_hiring_fit_raw=74, actual_hiring_fit_cap=49,
            actual_hiring_fit_cap_reasons=["missing_required_domain_and_core_system"],
            fit_category_scores={
                "direct_responsibilities": 30, "tools_domain": 10,
                "years_seniority_leadership": 15, "transferable_evidence": 11,
                "education_certifications": 5, "practical_requirements": 3,
            }, ats_similarity=42,
        )
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([assessed], [], [], output)
            markdown = (output / "latest.md").read_text(encoding="utf-8")
            payload = json.loads((output / "jobs.json").read_text(encoding="utf-8"))
        self.assertIn("Actual Hiring Fit: 49/100 (raw 74; capped at 49)", markdown)
        self.assertIn("missing_required_domain_and_core_system", markdown)
        self.assertIn("ATS/Resume Similarity: 42/100", markdown)
        self.assertEqual(payload["jobs"][0]["actual_hiring_fit_raw"], 74)

    def test_verified_and_unverified_jobs_are_separated(self):
        active = Job(
            "active-1", "test", "Example", "Operations Analyst", "India", "Remote",
            "Operations role", "https://example.test/active", active_status="active",
            screening_score=72, screening_reasons=["primary role"],
        )
        unverified = Job(
            "unknown-1", "test", "Example", "Data Operations Associate", "India", "Remote",
            "Data role", "https://example.test/unknown", active_status="unverified",
            screening_score=68, screening_reasons=["primary role"],
        )
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            active.screening_queue = "strong_shortlist"
            unverified.screening_queue = "review_queue"
            write_reports([active], [unverified], [], output, suppressed_count=2)
            markdown = (output / "latest.md").read_text(encoding="utf-8")
            payload = json.loads((output / "jobs.json").read_text(encoding="utf-8"))
        self.assertIn("Strong shortlist", markdown)
        self.assertIn("Review queue", markdown)
        self.assertEqual(payload["suppressed_count"], 2)
        self.assertIn("Actual Hiring Fit: Not assessed", markdown)
        self.assertEqual(payload["jobs"][0]["actual_hiring_fit"], None)
        self.assertEqual(len(payload["needs_verification"]), 1)
        self.assertEqual(report_section(payload, "needs_verification")[0]["id"], "unknown-1")

    def test_source_funnel_and_freshness_diagnostics_are_compact_and_structured(self):
        active = Job("a", "lever", "Example", "Operations Analyst", "India", "Remote", "Role", "https://example.test/a", active_status="active", verification_reason="verified_active", listing_age_days=12)
        unresolved = Job("u", "Adzuna", "Example", "Data Quality Analyst", "India", "", "Role", "https://example.test/u", active_status="unverified", verification_reason="http_blocked", source_type="aggregator", listing_age_days=400)
        diagnostic = {
            "source_id":"adzuna/india", "source_type":"aggregator", "status":"successful", "attempted":True,
            "jobs_returned":10, "jobs_retained":1, "passed_basic_eligibility":4, "rejected_by_eligibility":6,
            "hard_excluded":1, "duplicate_non_canonical":2, "submitted_for_verification":2,
            "verified_active":0, "verified_closed":0, "verification_unresolved":1,
            "strong_shortlist":0, "review_queue":1, "suppressed":9, "final_human_visible":1, "reason":"",
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([active], [unresolved], [], output, source_diagnostics=[diagnostic])
            payload = json.loads((output / "jobs.json").read_text(encoding="utf-8"))
            markdown = (output / "latest.md").read_text(encoding="utf-8")
        self.assertEqual(payload["source_diagnostics"][0]["final_human_visible"], 1)
        self.assertEqual(payload["verification_health"]["freshness_by_verification"]["stale_unverified_aggregator"][">365"], 1)
        self.assertIn("eligible 4", markdown)

    def test_markdown_limits_human_review_but_json_and_csv_keep_backlogs(self):
        strong = Job("strong", "lever", "Direct", "Strong Role", "India", "", "Role", "https://example.test/strong", screening_score=60)
        human = [Job(f"h-{index}", "test", "Example", f"Human Role {index}", "India", "", "Role", f"https://example.test/h/{index}", screening_score=40, review_disposition="human_review") for index in range(25)]
        backlog = Job("backlog", "test", "Example", "Backlog Role", "India", "", "Role", "https://example.test/backlog", review_disposition="verification_backlog")
        cold = Job("cold", "test", "Example", "Cold Role", "India", "", "Role", "https://example.test/cold", source_type="aggregator", listing_age_days=500, review_disposition="cold_verification_backlog")
        review = human + [backlog, cold]
        metrics = {
            "verification": {"verification_candidates_total": 27, "jobs_submitted": 10, "requests_attempted": 10},
            "deduplication": {"raw_records": 30, "exact_id_duplicates_removed": 1, "canonical_duplicates_removed": 2, "distinct_duplicate_groups": 3},
            "queue_health": {"human_review": 25, "verification_backlog": 1, "cold_verification_backlog": 1},
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([strong], review, [], output, human_review=human, verification_backlog=[backlog], cold_verification_backlog=[cold], operational_metrics=metrics)
            markdown = (output / "latest.md").read_text(encoding="utf-8")
            payload = json.loads((output / "jobs.json").read_text(encoding="utf-8"))
            csv_text = (output / "jobs.csv").read_text(encoding="utf-8-sig")
        self.assertIn("Strong Role", markdown)
        self.assertEqual(markdown.count("### [Human Role"), 20)
        self.assertNotIn("### [Backlog Role", markdown)
        self.assertNotIn("### [Cold Role", markdown)
        self.assertEqual(len(payload["review_queue"]), 27)
        self.assertEqual(len(payload["verification_backlog"]), 1)
        self.assertEqual(len(payload["cold_verification_backlog"]), 1)
        self.assertEqual(report_section(payload, "verification_backlog")[0]["id"], "backlog")
        self.assertIn("verification_backlog", csv_text)
        self.assertEqual(payload["operational_metrics"]["verification"]["requests_attempted"], 10)
        self.assertIn("HTTP requests 10", markdown)

    def test_operational_metrics_do_not_expose_sensitive_network_details(self):
        metrics = {
            "verification": {"requests_attempted": 2, "unsafe_destinations_rejected": 1},
            "deduplication": {}, "queue_health": {},
        }
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([], [], [], output, operational_metrics=metrics)
            combined = (output / "latest.md").read_text(encoding="utf-8") + (output / "jobs.json").read_text(encoding="utf-8")
        self.assertNotIn("127.0.0.1", combined)
        self.assertNotIn("redirect_targets", combined)

    def test_schema_v2_serializes_each_vacancy_once_and_preserves_decision_fields(self):
        job = Job(
            "req-123", "lever", "Example", "Operations Analyst", "Remote - India", "Remote",
            "Detailed responsibilities " * 500, "https://jobs.example.test/req-123",
            original_source_url="https://jobs.example.test/req-123", canonical_url="https://jobs.example.test/req-123",
            source_id="lever/example", eligibility_category="B", opportunity_tier=2,
            screening_queue="review_queue", review_disposition="human_review", screening_score=42,
            compensation="INR 12 LPA", mandatory_gaps=["advanced forecasting"],
            material_gaps=["forecasting ownership"], actual_hiring_fit=58, actual_hiring_fit_status="assessed",
            fit_assessment={
                "actual_hiring_fit": 58,
                "missing_mandatory_requirements": ["advanced forecasting"],
                "material_gaps": ["forecasting ownership"],
                "category_scores": {"direct_responsibilities": 25},
                "structured_requirements": [{"source_text": "large repeated source evidence" * 100}],
                "category_evidence": {"tools_domain": ["large repeated candidate evidence" * 100]},
            },
        )
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([], [job], [], output, human_review=[job])
            payload = json.loads((output / "jobs.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], 2)
        self.assertEqual(len(payload["review_queue"]), 1)
        self.assertEqual(len(payload["human_review"]), 1)
        record = payload["review_queue"][0]
        self.assertEqual(record["id"], "req-123")
        self.assertEqual(len(record["record_key"]), 64)
        self.assertEqual(payload["human_review"], [record["record_key"]])
        self.assertEqual(record["url"], "https://jobs.example.test/req-123")
        self.assertEqual(record["eligibility_category"], "B")
        self.assertEqual(record["opportunity_tier"], 2)
        self.assertEqual(record["mandatory_gaps"], ["advanced forecasting"])
        self.assertEqual(record["fit_assessment"]["actual_hiring_fit"], 58)
        self.assertNotIn("structured_requirements", record["fit_assessment"])
        self.assertNotIn("category_evidence", record["fit_assessment"])
        self.assertEqual(record["recommended_action"], "review_now")
        self.assertLessEqual(len(record["description"]), 2000)

    def test_queue_references_do_not_collide_when_providers_reuse_raw_ids(self):
        first = Job("123", "Adzuna", "First", "Operations Analyst", "India", "", "Role", "https://first.example/123", source_id="adzuna/india", review_disposition="human_review")
        second = Job("123", "Jooble", "Second", "CRM Associate", "India", "", "Role", "https://second.example/123", source_id="jooble/india", review_disposition="verification_backlog")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([], [first, second], [], output, human_review=[first], verification_backlog=[second])
            payload = json.loads((output / "jobs.json").read_text(encoding="utf-8"))
        self.assertNotEqual(payload["review_queue"][0]["record_key"], payload["review_queue"][1]["record_key"])
        self.assertEqual(report_section(payload, "human_review")[0]["company"], "First")
        self.assertEqual(report_section(payload, "verification_backlog")[0]["company"], "Second")

    def test_realistic_2226_job_stress_report_stays_bounded_and_csv_complete(self):
        large_description = "Responsibilities and requirements. " * 500
        detailed_fit = {
            "actual_hiring_fit": 55,
            "missing_mandatory_requirements": ["advanced forecasting"],
            "material_gaps": ["forecasting ownership"],
            "structured_requirements": [
                {"source_text": "Repeated requirement evidence " * 100} for _ in range(4)
            ],
            "category_evidence": {"tools_domain": ["Repeated evidence " * 100 for _ in range(4)]},
        }
        jobs = [
            Job(
                f"req-{index}", "aggregator", f"Employer {index}", f"Operations Role {index}",
                "India", "Hybrid", large_description, f"https://jobs.example.test/{index}",
                screening_queue="review_queue", review_disposition="verification_backlog",
                screening_score=35, eligibility_category="A", opportunity_tier=3,
                fit_assessment=detailed_fit, mandatory_gaps=["advanced forecasting"],
            )
            for index in range(2226)
        ]
        legacy_single = len(json.dumps(jobs[0].to_dict(), ensure_ascii=False).encode("utf-8"))
        legacy_repeated_estimate = legacy_single * len(jobs) * 5
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            write_reports([], jobs, [], output, verification_backlog=jobs)
            json_size = (output / "jobs.json").stat().st_size
            with (output / "jobs.csv").open(encoding="utf-8-sig") as handle:
                csv_rows = sum(1 for _ in handle) - 1
            payload = json.loads((output / "jobs.json").read_text(encoding="utf-8"))
        self.assertGreater(legacy_repeated_estimate, 100 * 1024 * 1024)
        self.assertLess(json_size, 25 * 1024 * 1024)
        self.assertEqual(len(payload["review_queue"]), 2226)
        self.assertEqual(len(payload["verification_backlog"]), 2226)
        self.assertEqual(csv_rows, 2226)

    def test_size_guard_preserves_previous_reports(self):
        job = Job("large", "test", "Example", "Operations", "India", "", "x" * 5000, "https://example.test/large")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            previous = {
                "jobs.json": b"previous-json",
                "jobs.csv": b"previous-csv",
                "latest.md": b"previous-markdown",
            }
            for name, content in previous.items():
                (output / name).write_bytes(content)
            with patch.dict(os.environ, {"JOB_SEARCH_MAX_PUBLIC_FILE_BYTES": "100", "JOB_SEARCH_MAX_PUBLIC_TOTAL_BYTES": "200"}):
                with self.assertRaises(PublicationSizeError):
                    write_reports([], [job], [], output)
            for name, content in previous.items():
                self.assertEqual((output / name).read_bytes(), content)


if __name__ == "__main__":
    unittest.main()
