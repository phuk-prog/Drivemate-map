import copy
import io
import json
from pathlib import PurePosixPath
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock

from map_refresh_guard import WORKFLOW, WORKFLOW_PATH, checked_reports, recover


class ReportPath(PurePosixPath):
    fixtures = {}

    def glob(self, pattern):
        return [type(self)(key) for key in self.fixtures if key.startswith("shard-")]

    def read_text(self, encoding=None):
        return json.dumps(self.fixtures[self.name])


class ReportsTest(unittest.TestCase):
    def setUp(self):
        self.directory = ReportPath("shards")
        ReportPath.fixtures = {
            "shard-00.json": {"entries": [{}], "failures": [], "noRoads": []},
            "shard-02.json": {"entries": [{}], "failures": [], "noRoads": []},
        }

    def test_requires_exact_planned_reports(self):
        self.assertEqual(checked_reports(self.directory, [0, 2]), 2)
        for expected in ([0], [0, 1, 2], [0, 0, 2], [False, 2], [], [16]):
            with self.subTest(expected=expected), self.assertRaises(ValueError):
                checked_reports(self.directory, expected)

    def test_rejects_cell_failure_even_with_entries(self):
        ReportPath.fixtures["shard-02.json"]["failures"].append({"id": "a"})
        with self.assertRaisesRegex(ValueError, "cells failed"):
            checked_reports(self.directory, [0, 2])

    def test_all_no_roads_is_allowed_per_shard_but_not_for_full_batch(self):
        ReportPath.fixtures = {"shard-00.json": {"entries": [], "failures": [], "noRoads": ["a"]}}
        self.assertEqual(checked_reports(self.directory, [0], allow_empty=True), 0)
        with self.assertRaisesRegex(ValueError, "No packs built"):
            checked_reports(self.directory, [0])
        ReportPath.fixtures["shard-00.json"]["noRoads"] = []
        with self.assertRaisesRegex(ValueError, "no reported cells"):
            checked_reports(self.directory, [0], allow_empty=True)


class RecoveryTest(unittest.TestCase):
    repo = "phuk-prog/Drivemate-map"
    sha = "a" * 40

    def setUp(self):
        self.valid_event = {
            "action": "completed",
            "workflow_run": {
                "status": "completed", "conclusion": "failure", "name": WORKFLOW,
                "path": WORKFLOW_PATH, "event": "schedule", "head_branch": "main",
                "head_repository": {"full_name": self.repo}, "head_sha": self.sha,
                "id": 12345, "run_attempt": 1,
            },
        }
        self.latest = dict(self.valid_event["workflow_run"])
        self.jobs = [
            {"name": "validate", "conclusion": "success"},
            {"name": "packs (4)", "conclusion": "success"},
            {"name": "packs (6)", "conclusion": "failure"},
            {"name": "catalog", "conclusion": "skipped"},
        ]
        self.main = {"object": {"sha": self.sha}}
        self.write = Mock()

    def read(self, suffix):
        if "/jobs?" in suffix:
            return {"jobs": self.jobs, "total_count": len(self.jobs)}
        if suffix.endswith("/heads/main"):
            return self.main
        return self.latest

    def recover(self, event=None, read=None):
        with redirect_stdout(io.StringIO()):
            return recover(event or self.valid_event, self.repo, read or self.read, self.write)

    def test_reruns_finished_current_attempt_once(self):
        self.assertTrue(self.recover())
        self.write.assert_called_once_with(
            ["gh", "api", "-X", "POST", f"repos/{self.repo}/actions/runs/12345/rerun-failed-jobs"],
            check=True,
        )

    def test_skips_forks_prs_non_main_and_other_workflows_without_api_calls(self):
        for key, value in [
            ("event", "pull_request"), ("head_branch", "other"),
            ("head_repository", {"full_name": "fork/Drivemate-map"}),
            ("path", ".github/workflows/not-maps.yml"), ("status", "in_progress"),
        ]:
            with self.subTest(key=key):
                event = copy.deepcopy(self.valid_event)
                event["workflow_run"][key] = value
                read = Mock(side_effect=AssertionError("must not read"))
                self.assertFalse(self.recover(event, read))
                read.assert_not_called()
        self.write.assert_not_called()

    def test_never_retries_catalog_failure(self):
        self.jobs[-1]["conclusion"] = "failure"
        self.assertFalse(self.recover())
        self.write.assert_not_called()

    def test_skips_duplicate_event_when_target_is_already_running(self):
        self.latest["status"] = "in_progress"
        self.assertFalse(self.recover())
        self.write.assert_not_called()

    def test_skips_old_main(self):
        self.main["object"]["sha"] = "b" * 40
        self.assertFalse(self.recover())
        self.write.assert_not_called()

    def test_reports_second_attempt_without_retry(self):
        self.valid_event["workflow_run"]["run_attempt"] = 2
        self.latest["run_attempt"] = 2
        self.assertFalse(self.recover())
        self.write.assert_not_called()
