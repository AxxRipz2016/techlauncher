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
