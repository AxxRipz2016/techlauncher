import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from techlauncher import LauncherError, personal_server, personal_sync
from techlauncher.paths import Layout


class PersonalSyncTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        directory = self.root / "server"
        personal_server.init_account(directory, "owner", "long password 123")
        self.server = personal_server.PersonalServer(directory, 0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.tmp.cleanup()

    def test_owner_can_transfer_and_old_data_is_preserved(self):
        src, dst = Layout(self.root / "src"), Layout(self.root / "dst")
        (src.mc_game / "saves" / "world").mkdir(parents=True)
        (src.mc_game / "saves" / "world" / "level.dat").write_bytes(b"my world")
        (dst.mc_game / "saves").mkdir(parents=True)
        (dst.mc_game / "saves" / "old").write_bytes(b"previous")
        client = personal_sync.Client(self.url)
        client.login("owner", "long password 123")
        personal_sync.save(client, src)
        previous = personal_sync.restore(client, dst)
        self.assertEqual((dst.mc_game / "saves" / "world" / "level.dat").read_bytes(), b"my world")
        self.assertEqual((previous[0] / "saves" / "old").read_bytes(), b"previous")
        client.logout()
        with self.assertRaises(LauncherError):
            personal_sync.restore(client, dst)

    def test_rejects_bad_password_and_second_account(self):
        client = personal_sync.Client(self.url)
        with self.assertRaises(LauncherError):
            client.login("owner", "wrong password")
        with self.assertRaises(LauncherError):
            personal_server.init_account(self.server.directory, "other", "long password 123")
        self.assertNotIn("long password 123", (self.server.directory / "account.json").read_text())

    def test_rejects_remote_plain_http(self):
        with self.assertRaises(LauncherError):
            personal_sync.Client("http://example.com:3055")
        self.assertEqual(personal_sync.Client("https://example.com").scheme, "https")

    def test_failed_or_corrupt_upload_keeps_current_copy(self):
        src = Layout(self.root / "src")
        src.mc_game.mkdir(parents=True)
        (src.mc_game / "world").write_bytes(b"old")
        client = personal_sync.Client(self.url)
        client.login("owner", "long password 123")
        personal_sync.save(client, src)
        path = self.server.directory / "backup.zip"
        before = path.read_bytes()
        broken = self.root / "broken.zip"
        broken.write_bytes(b"invalid")
        with self.assertRaises(LauncherError):
            client.upload(broken)
        self.assertEqual(path.read_bytes(), before)

    def test_quick_backup_is_separate_and_preserves_games_and_mods(self):
        src, dst = Layout(self.root / "src"), Layout(self.root / "dst")
        for layout in (src, dst):
            (layout.mc_game / "saves" / "world").mkdir(parents=True)
            (layout.mc_game / "mods").mkdir()
            inst = layout.scp_instances / "my-scp"
            (inst / "Saves").mkdir(parents=True)
            (inst / "techlauncher-instance.json").write_text(json.dumps(
                {"name": "my-scp", "version": "v1", "exe": "game.exe", "created": "now"}))
            (inst / "game.exe").write_bytes(b"executable")
        (src.mc_game / "saves" / "world" / "level.dat").write_bytes(b"source world")
        (src.mc_game / "mods" / "mod.jar").write_bytes(b"source mod")
        (src.scp_instances / "my-scp" / "Saves" / "save").write_bytes(b"source save")
        (src.scp_instances / "my-scp" / "options.ini").write_text("source options")
        (dst.mc_game / "mods" / "mod.jar").write_bytes(b"keep destination mod")
        (dst.scp_instances / "my-scp" / "Saves" / "save").write_bytes(b"destination save")
        client = personal_sync.Client(self.url)
        client.login("owner", "long password 123")
        personal_sync.save(client, src, "full")
        full_before = (self.server.directory / "backup.zip").read_bytes()
        personal_sync.save(client, src, "quick")
        self.assertEqual((self.server.directory / "backup.zip").read_bytes(), full_before)
        self.assertTrue((self.server.directory / "backup.quick.zip").is_file())
        personal_sync.restore(client, dst, "quick")
        self.assertEqual((dst.mc_game / "saves" / "world" / "level.dat").read_bytes(), b"source world")
        self.assertEqual((dst.mc_game / "mods" / "mod.jar").read_bytes(), b"keep destination mod")
        self.assertEqual((dst.scp_instances / "my-scp" / "game.exe").read_bytes(), b"executable")
        self.assertEqual((dst.scp_instances / "my-scp" / "Saves" / "save").read_bytes(), b"source save")

    def test_quick_restore_refuses_missing_scp_instance_before_changing_worlds(self):
        src, dst = Layout(self.root / "src"), Layout(self.root / "dst")
        (src.mc_game / "saves").mkdir(parents=True)
        (src.mc_game / "saves" / "world").write_text("new")
        (dst.mc_game / "saves").mkdir(parents=True)
        (dst.mc_game / "saves" / "world").write_text("old")
        inst = src.scp_instances / "my-scp"
        (inst / "Saves").mkdir(parents=True)
        (inst / "techlauncher-instance.json").write_text(json.dumps(
            {"name": "my-scp", "version": "v1", "exe": "game.exe", "created": "now"}))
        client = personal_sync.Client(self.url)
        client.login("owner", "long password 123")
        personal_sync.save(client, src, "quick")
        with self.assertRaisesRegex(LauncherError, "my-scp"):
            personal_sync.restore(client, dst, "quick")
        self.assertEqual((dst.mc_game / "saves" / "world").read_text(), "old")
