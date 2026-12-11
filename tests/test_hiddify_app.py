import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from techlauncher import LauncherError, hiddify_app
from techlauncher.paths import Layout


class HiddifyTest(unittest.TestCase):
    def test_invalid_download_keeps_previous_binary(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(hiddify_app.platform, "machine", return_value="x86_64"), \
                mock.patch.object(hiddify_app.urllib.request, "urlopen", return_value=io.BytesIO(b"invalid")):
            layout = Layout(Path(d))
            existing = hiddify_app.binary(layout)
            existing.parent.mkdir(parents=True)
            existing.write_bytes(b"previous")
            with self.assertRaisesRegex(LauncherError, "Контрольная сумма"):
                hiddify_app.install(layout, log=lambda s: None)
            self.assertEqual(existing.read_bytes(), b"previous")


if __name__ == "__main__":
    unittest.main()
