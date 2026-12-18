"""Offline regressions for explicit approval and durable result failures."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from aurex_workflows import JobRequest, WorkflowEngine


class WorkflowPromotionSafetyTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.db = Path(self.directory.name) / "workflow.db"
        self.engine = WorkflowEngine(self.db)

    def events(self, job):
        with closing(sqlite3.connect(self.db)) as conn:
            return [row[0] for row in conn.execute(
                "SELECT action FROM events WHERE job_id=? ORDER BY seq", (job,)
            )]

    def test_non_boolean_approval_is_rejected(self):
        for value in (False, None, 0, 1, "false", "true", [True], {}):
            with self.subTest(value=value):
                job = self.engine.submit(JobRequest("training_plan", {}))
                with self.assertRaises(PermissionError):
                    self.engine.approve(job, human_approval=value)
                self.assertEqual(self.engine.inspect(job)["state"], "PENDING_APPROVAL")
                self.assertEqual(self.events(job), ["SUBMITTED"])

    def test_true_approval_still_works(self):
        job = self.engine.submit(JobRequest("training_plan", {}))
        self.engine.approve(job, human_approval=True)
        self.engine.execute(job)
        self.assertEqual(self.engine.inspect(job)["state"], "COMPLETED")
        self.assertEqual(self.events(job), ["SUBMITTED", "HUMAN_APPROVED", "STARTED", "COMPLETED"])

    def test_invalid_results_are_durably_failed(self):
        for result in ({"value": float("nan")}, {"value": object()}, None, []):
            with self.subTest(result=repr(result)):
                job = self.engine.submit(JobRequest("training_plan", {}))
                self.engine.approve(job, human_approval=True)
                with patch.object(self.engine, "_local_evaluation", return_value=result):
                    with self.assertRaises((TypeError, ValueError)):
                        self.engine.execute(job)
                self.assertEqual(self.engine.inspect(job)["state"], "FAILED")
                self.assertIsNone(self.engine.inspect(job)["result"])
                self.assertEqual(self.events(job), ["SUBMITTED", "HUMAN_APPROVED", "STARTED", "FAILED"])
                with self.assertRaises(PermissionError):
                    self.engine.execute(job)

    def test_database_context_closes_on_success_and_failure(self):
        with self.engine._db() as conn:
            conn.execute("SELECT 1")
        with self.assertRaises(sqlite3.ProgrammingError):
            conn.execute("SELECT 1")
        with self.assertRaises(RuntimeError):
            with self.engine._db() as failed_conn:
                raise RuntimeError("synthetic failure")
        with self.assertRaises(sqlite3.ProgrammingError):
            failed_conn.execute("SELECT 1")
