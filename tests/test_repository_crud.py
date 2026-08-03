from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

from app import database

USER_A = "11111111-1111-4111-8111-111111111111"


class RepositoryCRUDTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tempdir.name, "crud.db")
        self.path_patch = patch.object(database, "DB_PATH", self.db_path)
        self.path_patch.start()
        await database.init_db()

    async def asyncTearDown(self):
        self.path_patch.stop()
        self.tempdir.cleanup()

    async def test_conversation_and_message_crud(self):
        conversation = await database.create_conversation(USER_A, "Original")
        self.assertEqual("Original", conversation["title"])
        self.assertEqual(USER_A, conversation["user_id"])

        listed = await database.get_user_conversations(USER_A)
        self.assertEqual([conversation["id"]], [item["id"] for item in listed])

        updated = await database.update_conversation(USER_A, conversation["id"], title="Updated")
        self.assertEqual("Updated", updated["title"])

        message = await database.save_chat_message(
            conversation_id=conversation["id"],
            user_id=USER_A,
            role="user",
            text="hello",
            attachments=[{"id": "asset"}],
        )
        self.assertEqual([{"id": "asset"}], message["attachments"])
        message = await database.update_chat_message(USER_A, message["id"], text="edited")
        self.assertEqual("edited", message["text"])
        messages = await database.get_conversation_messages(USER_A, conversation["id"])
        self.assertEqual([message["id"]], [item["id"] for item in messages])

        self.assertTrue(await database.delete_conversation(USER_A, conversation["id"]))
        self.assertEqual({}, await database.get_conversation(USER_A, conversation["id"]))
        self.assertEqual([], await database.get_conversation_messages(USER_A, conversation["id"]))

    async def test_media_crud_stats_and_generated_metadata_merge(self):
        task = await database.create_task_record(
            user_id=USER_A,
            model="model",
            prompt="prompt",
            input_path="",
            volcano_task_id="upstream-media",
        )
        media = await database.add_to_media_library(
            user_id=USER_A,
            name="result.mp4",
            file_type="video",
            storage_path=f"users/{USER_A}/videos/result.mp4",
            source_type="generated",
            task_id=task["id"],
            metadata={"initial": True},
        )
        self.assertEqual(USER_A, media["user_id"])

        changed = await database.update_generated_media_by_task(
            user_id=USER_A,
            task_id=task["id"],
            file_size=123,
            width=1280,
            height=720,
            metadata={"final": True},
        )
        self.assertTrue(changed)
        listed = await database.get_media_library(USER_A)
        self.assertEqual(1, len(listed))
        self.assertEqual({"initial": True, "final": True}, listed[0]["metadata"])
        self.assertEqual(123, listed[0]["file_size"])

        stats = await database.get_media_library_stats(USER_A)
        self.assertEqual(1, stats["total_items"])
        self.assertEqual(1, stats["total_videos"])
        self.assertEqual(1, stats["total_generated"])

        deleted = await database.delete_media_library_item(media["id"], USER_A)
        self.assertEqual(media["id"], deleted["id"])
        self.assertEqual([], await database.get_media_library(USER_A))
