import os
import tempfile
import unittest
from unittest.mock import patch

from app import database

USER_A = "11111111-1111-4111-8111-111111111111"
USER_B = "22222222-2222-4222-8222-222222222222"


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
            user_id=USER_A,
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
            user_id=USER_A,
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
        await database.finalize_task_submission(USER_A, task["id"], "upstream", "", [], {}, {})
        first = await database.claim_task_finalization(USER_A, task["id"])
        second = await database.claim_task_finalization(USER_A, task["id"])
        self.assertIsNotNone(first)
        self.assertIsNone(second)

    async def test_task_ids_and_submission_keys_are_isolated_by_owner(self):
        common = dict(
            submission_key="shared-key",
            request_fingerprint="shared-fingerprint",
            model="model",
            prompt="prompt",
            ratio="16:9",
            duration=4,
            resolution="720p",
            generate_audio=True,
            watermark=False,
        )
        task_a, created_a = await database.reserve_task_submission(user_id=USER_A, **common)
        task_b, created_b = await database.reserve_task_submission(user_id=USER_B, **common)
        self.assertTrue(created_a and created_b)
        self.assertNotEqual(task_a["id"], task_b["id"])
        self.assertEqual({}, await database.get_task(USER_A, task_b["id"]))
        self.assertEqual([], await database.get_user_tasks("33333333-3333-4333-8333-333333333333"))
        self.assertEqual({}, await database.update_task_status(USER_A, task_b["id"], "cancelled"))
        self.assertEqual("submitting", (await database.get_task(USER_B, task_b["id"]))["status"])

if __name__ == "__main__":
    unittest.main()
