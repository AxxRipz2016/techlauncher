import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from techlauncher import LauncherError
from techlauncher.mc import modrinth


class CatalogTest(unittest.TestCase):
    def test_plan_includes_required_dependencies(self):
        def file(name):
            return {"primary": True, "filename": name, "url": "https://example.com/" + name,
                    "hashes": {"sha1": "a" * 40}}
        data = {
            "AAAAAAAA": {"id": "11111111", "files": [file("main.jar")],
                         "dependencies": [{"dependency_type": "required", "project_id": "BBBBBBBB"}]},
            "BBBBBBBB": {"id": "22222222", "files": [file("dependency.jar")], "dependencies": []},
        }
        def query(path, params):
            return [data[path.split("/")[2]]]
        with mock.patch.object(modrinth, "_query", side_effect=query):
            files = modrinth.plan("AAAAAAAA", "1.20.1", "fabric")
        self.assertEqual([f["filename"] for f in files], ["dependency.jar", "main.jar"])

    def test_existing_different_file_is_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "mod.jar").write_bytes(b"my existing mod")
            item = {"filename": "mod.jar", "hashes": {"sha1": hashlib.sha1(b"other").hexdigest()}}
            with self.assertRaises(LauncherError):
                modrinth.install([item], root)
            self.assertEqual((root / "mod.jar").read_bytes(), b"my existing mod")

    def test_rejects_bad_download_filename(self):
        version = {"id": "11111111", "files": [{"primary": True, "filename": "../bad.jar",
                   "url": "https://example.com/a", "hashes": {"sha1": "a" * 40}}]}
        with mock.patch.object(modrinth, "_query", return_value=[version]):
            with self.assertRaises(LauncherError):
                modrinth.plan("AAAAAAAA", "1.20.1", "fabric")
