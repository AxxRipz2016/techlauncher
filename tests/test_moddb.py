import unittest
from unittest import mock
import io
import tempfile
import zipfile
from pathlib import Path

from techlauncher import LauncherError, moddb
from techlauncher.moddb import _Parser
from techlauncher.paths import Layout


class ModDBTest(unittest.TestCase):
    def test_extracts_only_mod_rows(self):
        parser = _Parser()
        parser.feed('''<div class="row rowcontent clear">
          <a class="image" href="/mods/example"><img src="https://media.moddb.com/p.png"></a>
          <div class="content"><h4><a href="/mods/example">Example mod</a></h4>
          <p>New rooms &amp; enemies.</p></div></div>''')
        self.assertEqual(len(parser.items), 1)
        self.assertEqual(parser.items[0]["title"], "Example mod")
        self.assertEqual(parser.items[0]["description"], "New rooms & enemies.")
        self.assertEqual(parser.items[0]["url"], "https://www.moddb.com/mods/example")

    def test_selects_moddb_mirror(self):
        pages = ['<a href="/downloads/start/123">Download</a>',
                 '<a href="/downloads/mirror/123/45/abc123">Mirror</a>']
        with mock.patch.object(moddb, "_read", side_effect=pages):
            self.assertEqual(moddb.mirror("https://www.moddb.com/mods/example/downloads/file"),
                             "https://www.moddb.com/downloads/mirror/123/45/abc123")

    def test_rejects_external_file_page(self):
        with self.assertRaises(LauncherError):
            moddb.mirror("https://example.com/mods/x/downloads/y")

    def test_installs_full_zip_as_separate_instance(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as zf:
            zf.writestr("Game/SCP Containment Breach.exe", b"test executable")
            zf.writestr("Game/Saves/example", b"save")
        class Response(io.BytesIO):
            headers = {"Content-Length": str(len(data.getvalue()))}
            def geturl(self):
                return "https://fmt1.dl.dbolical.com/test.zip"
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(moddb, "mirror", return_value="https://www.moddb.com/downloads/mirror/1/1/a"), \
                    mock.patch.object(moddb, "urlopen", return_value=Response(data.getvalue())):
                inst = moddb.install("https://www.moddb.com/mods/test/downloads/file", Layout(Path(d)), log=lambda x: None)
            self.assertTrue(inst.exe_path.is_file())
            self.assertEqual((inst.dir / "Saves" / "example").read_bytes(), b"save")
