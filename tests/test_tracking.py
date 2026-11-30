import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from job_search.core import Job
from job_search.notify import build_slack_message
from job_search.report import write_reports
from job_search.tracking import (
    ALLOWED_STATES, TrackingStore, is_publicly_suppressed,
    load_public_suppressions, public_suppression_hashes, resolve_private_state_path,
)


class TrackingTests(unittest.TestCase):
    def test_every_allowed_state_can_be_saved_with_history(self):
        with tempfile.TemporaryDirectory() as directory:
            store = TrackingStore(Path(directory) / "private" / "state.json", Path(directory))
            for state in sorted(ALLOWED_STATES):
                store.set_status("job-1", state)
            record = store.load()["jobs"]["job-1"]
            self.assertEqual(record["state"], sorted(ALLOWED_STATES)[-1])
            self.assertEqual(len(record["history"]), len(ALLOWED_STATES))

    def test_invalid_state_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            store = TrackingStore(Path(directory) / "private" / "state.json", Path(directory))
            with self.assertRaises(ValueError):
                store.set_status("job-1", "maybe")

    def test_environment_path_overrides_ignored_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            custom = root / "private-two" / "state.json"
            with patch.dict(os.environ, {"JOB_SEARCH_PRIVATE_STATE": str(custom)}):
                self.assertEqual(resolve_private_state_path(root), custom.resolve())

    def test_refuses_public_repository_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for unsafe in (root / "output" / "state.json", root / "data" / "state.json", root / "config" / "state.json"):
                with self.subTest(path=unsafe):
                    with self.assertRaises(ValueError):
                        TrackingStore(unsafe, root)

    def test_arbitrary_in_repo_path_must_be_git_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(ValueError):
                TrackingStore(root / "misc-private" / "state.json", root)

    def test_ignored_private_fallback_is_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = TrackingStore(root / "private" / "application_state.json", root)
            store.set_status("job-1", "saved")
            self.assertTrue(store.path.exists())

    def test_private_values_never_enter_public_reports_or_slack(self):
        secret = "PRIVATE_INTERVIEW_NOTE_9274"
        job = Job(
            "job-1", "test", "Example", "Operations Analyst", "India", "Remote",
            "Operations role", "https://example.test/job", active_status="active",
            screening_score=50, screening_queue="strong_shortlist",
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = TrackingStore(root / "private" / "state.json", root)
            store.set_status(job.id, "interview", note=secret)
            output = root / "public-output"
            write_reports([job], [], [], output)
            public_text = "\n".join(path.read_text(encoding="utf-8-sig") for path in output.iterdir())
            message = build_slack_message({"jobs": [{**job.to_dict(), "private_note": secret}], "errors": []}) or ""
        self.assertNotIn(secret, public_text)
        self.assertNotIn(secret, message)

    def test_actionable_filter_excludes_applied_and_preserves_saved(self):
        from job_search.tracking import actionable_jobs
        jobs = [Job(key, "test", "Example", "Operations Analyst", "India", "", "Role", f"https://example.test/{key}") for key in ("applied", "saved", "unknown")]
        payload = {"jobs": {"applied": {"state": "applied", "note": "private"}, "saved": {"state": "saved"}}}
        self.assertEqual([j.id for j in actionable_jobs(jobs, payload)], ["saved", "unknown"])

    def test_actionable_command_includes_human_review(self):
        from job_search.cli import main
        from contextlib import redirect_stdout
        from io import StringIO
        strong = Job("strong", "test", "Example", "Strong role", "India", "", "Role", "https://example.test/strong", screening_queue="strong_shortlist")
        review = Job("review", "test", "Example", "Review role", "India", "", "Role", "https://example.test/review", screening_queue="review_queue", review_disposition="human_review")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            write_reports([strong], [review], [], root / "output", human_review=[review])
            store = TrackingStore(root / "private" / "application_state.json", root)
            store.set_status("strong", "applied")
            output = StringIO()
            with patch("job_search.cli.ROOT", root), patch.dict(os.environ, {"JOB_SEARCH_PRIVATE_STATE": str(store.path)}), redirect_stdout(output):
                self.assertEqual(main(["actionable"]), 0)
            self.assertIn("Review role", output.getvalue())
            self.assertNotIn("Strong role", output.getvalue())

    def test_loading_missing_private_state_is_non_mutating(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "private" / "state.json"
            store = TrackingStore(path, Path(directory))
            self.assertEqual(store.load(), {"version": 1, "jobs": {}})
            self.assertFalse(path.exists())

    def test_public_suppression_contains_only_irreversible_exact_vacancy_hashes(self):
        applied = Job("lever:employer:req-1", "lever", "Employer", "Operations Analyst", "India", "", "Role", "https://example.test/1")
        new_requisition = Job("lever:employer:req-2", "lever", "Employer", "Operations Analyst", "India", "", "Role", "https://example.test/2")
        hashes = public_suppression_hashes(applied)
        self.assertTrue(is_publicly_suppressed(applied, hashes))
        self.assertFalse(is_publicly_suppressed(new_requisition, hashes))
        self.assertNotIn("Employer", json.dumps(sorted(hashes)))
        self.assertNotIn("Operations Analyst", json.dumps(sorted(hashes)))

    def test_public_suppression_schema_rejects_metadata_or_invalid_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "suppressions.json"
            path.write_text(json.dumps({"schema_version": 1, "vacancy_identity_hashes": ["not-a-hash"]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_public_suppressions(path)


if __name__ == "__main__":
    unittest.main()
