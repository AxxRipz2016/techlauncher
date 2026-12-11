import io
import json
import unittest
from unittest import mock

from techlauncher import LauncherError, flathub_catalog


class FlathubCatalogTest(unittest.TestCase):
    def test_search_reads_metadata_and_ignores_invalid_ids(self):
        data = {"hits": [{"app_id": "org.videolan.VLC", "name": "VLC", "developer_name": "VideoLAN",
                          "icon": "https://dl.flathub.org/media/icons/128x128/org.videolan.VLC.png"},
                         {"app_id": "--system", "name": "Invalid"}], "page": 2, "totalPages": 3}
        with mock.patch.object(flathub_catalog, "urlopen", return_value=io.BytesIO(json.dumps(data).encode())) as urlopen:
            result = flathub_catalog.search("vlc", 2)
        self.assertEqual([x["id"] for x in result["items"]], ["org.videolan.VLC"])
        self.assertEqual(result["pages"], 3)
        self.assertEqual(json.loads(urlopen.call_args.args[0].data)["page"], 2)

    def test_network_failure_reports_error(self):
        with mock.patch.object(flathub_catalog, "urlopen", side_effect=OSError("offline")):
            with self.assertRaises(LauncherError):
                flathub_catalog.search("vlc")
