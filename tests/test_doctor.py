import tempfile
import unittest
from pathlib import Path
from unittest import mock

from techlauncher import doctor
from techlauncher.paths import Layout


class ReportTest(unittest.TestCase):
    def test_report_contains_checks_and_masks_paths_and_tokens(self):
        with tempfile.TemporaryDirectory() as d:
            layout = Layout(Path(d))
            checks = [doctor.Check(doctor.WARN, "Wine", "ошибка")]
            log = f"{layout.main_dir}/wine: kernel32.dll --accessToken secret123"
            with mock.patch.object(doctor, "run", return_value=checks), \
                    mock.patch.object(doctor, "_graphics_info", return_value=["renderer: test"]):
                report = doctor.report(layout, log)
            self.assertIn("kernel32.dll", report)
            self.assertIn("renderer: test", report)
            self.assertIn("[!!] Wine", report)
            self.assertNotIn(str(layout.main_dir), report)
            self.assertNotIn("secret123", report)

    def test_no_recent_launch_is_explicit(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(doctor, "run", return_value=[]), \
                mock.patch.object(doctor, "_graphics_info", return_value=[]):
            self.assertIn("Данных нет", doctor.report(Layout(Path(d))))
