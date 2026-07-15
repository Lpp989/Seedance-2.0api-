import os
import tempfile
import unittest
from unittest.mock import patch

from app import database
from app.costs import estimate_task_cost


class TaskSafetyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tempdir.name, "test.db")
        self.path_patch = patch.object(database, "DB_PATH", self.db_path)
        self.path_patch.start()
        await database.init_db()

    async def asyncTearDown(self):
        self.path_patch.stop()
        self.tempdir.cleanup()

    async def test_same_submission_key_only_reserves_once(self):
        args = dict(
            submission_key="click-1",
            request_fingerprint="fingerprint-1",
            model="model",
            prompt="prompt",
            ratio="16:9",
            duration=4,
            resolution="720p",
            generate_audio=True,
            watermark=False,
        )
        first, first_created = await database.reserve_task_submission(**args)
        second, second_created = await database.reserve_task_submission(**args)
        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(first["id"], second["id"])

    async def test_finalization_lock_has_single_owner(self):
        task, _ = await database.reserve_task_submission(
            submission_key="click-2",
            request_fingerprint="fingerprint-2",
            model="model",
            prompt="prompt",
            ratio="16:9",
            duration=4,
            resolution="720p",
            generate_audio=True,
            watermark=False,
        )
        await database.finalize_task_submission(task["id"], "upstream", "", [], {}, {})
        first = await database.claim_task_finalization(task["id"])
        second = await database.claim_task_finalization(task["id"])
        self.assertIsNotNone(first)
        self.assertIsNone(second)

    def test_cost_estimate_reflects_resolution(self):
        low = estimate_task_cost("standard-model", 4, "720p", False)
        high = estimate_task_cost("standard-model", 4, "1080p", False)
        self.assertGreater(high["estimated_tokens"], low["estimated_tokens"])
        self.assertGreater(low["estimated_tokens"], 0)

    def test_cost_estimate_matches_calibration_samples_and_token_billing(self):
        standard = estimate_task_cost("standard-model", 4, "720p", True)
        fast = estimate_task_cost(database.settings.SEEDANCE20_MODEL_ID, 10, "480p", True, has_references=True)
        self.assertLess(abs(standard["estimated_tokens"] - 87300), 500)
        self.assertLess(abs(fast["estimated_tokens"] - 100858), 500)
        self.assertEqual(standard["estimated_tokens"], standard["billable_tokens"])
        self.assertEqual(0.5728, standard["estimated_cost_usd"])


if __name__ == "__main__":
    unittest.main()
