"""Unit tests for move_conversation and move_bridge."""

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS_DIR: Path = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import move_bridge  # noqa: E402
import move_conversation  # noqa: E402


class TestValidation(unittest.TestCase):
    """Tests for conversation ID validation and project resolution."""

    def test_validate_conv_id_accepts_valid_ids(self) -> None:
        self.assertEqual(move_conversation.validate_conv_id("abc-123_XYZ"), "abc-123_XYZ")
        self.assertTrue(move_bridge._is_valid_conv_id("f9110a32-5447-4202-a00e-960a0273330a"))

    def test_validate_conv_id_rejects_traversal(self) -> None:
        for bad in ("", "../secret", "a/b", "a\\b", "id with spaces", ".."):
            with self.assertRaises(ValueError):
                move_conversation.validate_conv_id(bad)
            self.assertFalse(move_bridge._is_valid_conv_id(bad))

    def test_resolve_project_variants(self) -> None:
        projects: dict = {
            "outside-of-project": {"id": "outside-of-project", "name": "No Project", "folderUri": ""},
            "proj-1": {"id": "proj-1", "name": "Alpha App", "folderUri": "file:///tmp/alpha"},
        }
        self.assertEqual(move_conversation.resolve_project("no project", projects)["id"], "outside-of-project")
        self.assertEqual(move_conversation.resolve_project("proj-1", projects)["id"], "proj-1")
        self.assertEqual(move_conversation.resolve_project("alpha app", projects)["id"], "proj-1")
        self.assertEqual(move_conversation.resolve_project("Alpha", projects)["id"], "proj-1")
        with self.assertRaises(ValueError):
            move_conversation.resolve_project("nonexistent", projects)


class TestProtobufAndMoves(unittest.TestCase):
    """Tests for lossless protobuf encoding/decoding and SQLite move execution."""

    def test_proto_roundtrip_and_metadata_update(self) -> None:
        raw_meta: bytes = move_conversation.encode_proto([
            (2, 0, 42),
            (18, 2, b"old-proj"),
            (25, 2, b"keep-me"),
        ])
        updated: bytes = move_conversation.update_metadata_blob(
            raw_meta,
            "new-proj",
            "file:///workspace/demo",
        )
        fields: dict = {fnum: (wire, val) for fnum, wire, val in move_conversation.parse_proto(updated)}
        self.assertEqual(fields[2], (0, 42))
        self.assertEqual(fields[7], (2, b"file:///workspace/demo"))
        self.assertEqual(fields[18], (2, b"new-proj"))
        self.assertEqual(fields[25], (2, b"keep-me"))

        moved_outside: bytes = move_conversation.update_metadata_blob(updated, "outside-of-project", "")
        outside_fields: dict = {fnum: (wire, val) for fnum, wire, val in move_conversation.parse_proto(moved_outside)}
        self.assertNotIn(1, outside_fields)
        self.assertNotIn(7, outside_fields)
        self.assertEqual(outside_fields[18], (2, b"outside-of-project"))
        self.assertEqual(outside_fields[25], (2, b"keep-me"))

    def test_perform_moves_updates_sqlite_and_hub_pb(self) -> None:
        cid: str = "11111111-2222-3333-4444-555555555555"
        with tempfile.TemporaryDirectory() as td:
            base: Path = Path(td)
            (base / "conversations").mkdir()

            conv_db: Path = base / "conversations" / f"{cid}.db"
            cconn = sqlite3.connect(str(conv_db))
            cconn.execute("CREATE TABLE trajectory_metadata_blob (id TEXT PRIMARY KEY, data BLOB)")
            cconn.execute(
                "INSERT INTO trajectory_metadata_blob (id, data) VALUES ('main', ?)",
                (move_conversation.encode_proto([(18, 2, b"outside-of-project")]),),
            )
            cconn.commit()
            cconn.close()

            raw_summary: bytes = move_conversation.encode_proto([
                (17, 2, move_conversation.encode_proto([(18, 2, b"outside-of-project")])),
            ])
            sconn = sqlite3.connect(str(base / "conversation_summaries.db"))
            sconn.execute(
                "CREATE TABLE conversation_summaries ("
                "conversation_id TEXT PRIMARY KEY, project_id TEXT, workspace_uris TEXT, "
                "raw_summary BLOB, step_count INTEGER)"
            )
            sconn.execute(
                "CREATE TABLE conversations_fts (conversation_id TEXT, title TEXT, workspace TEXT, project TEXT)"
            )
            sconn.execute(
                "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)",
                (cid, "outside-of-project", "", raw_summary, 5),
            )
            sconn.execute(
                "INSERT INTO conversations_fts VALUES (?, ?, ?, ?)",
                (cid, "Test Chat", "", ""),
            )
            sconn.commit()
            sconn.close()

            hub_pb: Path = base / "agyhub_summaries_proto.pb"
            entry: bytes = move_conversation.encode_proto([(1, 2, cid.encode("utf-8")), (2, 2, raw_summary)])
            hub_pb.write_bytes(move_conversation.encode_proto([(1, 2, entry)]))

            target: dict = {"id": "proj-1", "name": "Alpha App", "folderUri": "file:///workspace/alpha"}
            res: dict = move_conversation.perform_moves(base, [cid], target)

            self.assertEqual(len(res["moved"]), 1)
            self.assertEqual(res["moved"][0]["to_project"], "proj-1")
            self.assertEqual(res["hub_cache_updated"], [cid])

            sconn = sqlite3.connect(str(base / "conversation_summaries.db"))
            row = sconn.execute(
                "SELECT project_id, workspace_uris FROM conversation_summaries WHERE conversation_id=?",
                (cid,),
            ).fetchone()
            fts_row = sconn.execute(
                "SELECT workspace, project FROM conversations_fts WHERE conversation_id=?",
                (cid,),
            ).fetchone()
            sconn.close()

            self.assertEqual(row[0], "proj-1")
            self.assertEqual(json.loads(row[1]), ["file:///workspace/alpha"])
            self.assertEqual(fts_row, ("Alpha App", "Alpha App"))

    def test_prune_old_backups_respects_keep_limit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            backup_root: Path = Path(td) / "backups"
            backup_root.mkdir()
            for idx in range(5):
                d: Path = backup_root / f"move_20260101_00000{idx}_000000"
                d.mkdir()

            orig_root: Path = move_conversation.BACKUP_ROOT
            try:
                move_conversation.BACKUP_ROOT = backup_root
                removed: int = move_conversation.prune_old_backups(keep=2)
                remaining: list = [p for p in backup_root.iterdir() if p.is_dir()]
                self.assertEqual(removed, 3)
                self.assertEqual(len(remaining), 2)
            finally:
                move_conversation.BACKUP_ROOT = orig_root


if __name__ == "__main__":
    unittest.main()
