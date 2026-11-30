import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from job_search.publication import (
    PublicationSizeError,
    classify_push_failure,
    validate_paths,
    validate_payload_sizes,
)


class PublicationSafetyTests(unittest.TestCase):
    def test_permanent_large_file_rejection_is_not_retryable(self):
        output = "remote: error: GH001: Large files detected. File output/jobs.json is 150.49 MB"
        self.assertEqual(classify_push_failure(output), "permanent")

    def test_temporary_non_fast_forward_is_retryable(self):
        output = "! [rejected] HEAD -> main (non-fast-forward)\nfailed to push some refs"
        self.assertEqual(classify_push_failure(output), "retryable")

    def test_unknown_push_failure_fails_closed(self):
        self.assertEqual(classify_push_failure("remote rejected the update"), "permanent")

    def test_file_and_total_limits_are_configurable(self):
        with patch.dict(os.environ, {
            "JOB_SEARCH_MAX_PUBLIC_FILE_BYTES": "10",
            "JOB_SEARCH_MAX_PUBLIC_TOTAL_BYTES": "15",
        }):
            self.assertEqual(validate_payload_sizes({"a": b"123", "b": b"456"}), {"a": 3, "b": 3})
            with self.assertRaises(PublicationSizeError):
                validate_payload_sizes({"large": b"x" * 11})
            with self.assertRaises(PublicationSizeError):
                validate_payload_sizes({"a": b"x" * 8, "b": b"y" * 8})

    def test_prepublication_check_requires_every_allowlisted_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            existing = root / "jobs.json"
            existing.write_text("{}", encoding="utf-8")
            with self.assertRaises(PublicationSizeError):
                validate_paths([existing, root / "missing.json"])


if __name__ == "__main__":
    unittest.main()
