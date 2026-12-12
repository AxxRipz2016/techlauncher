import tempfile
import unittest
from pathlib import Path
from unittest import mock

from techlauncher import LauncherError, cli, qt_bootstrap
from techlauncher.paths import Layout


class QtBootstrapTest(unittest.TestCase):
    def test_existing_user_qt_is_reused_without_install(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(qt_bootstrap.browser_graphical, "install") as install, \
                mock.patch.object(qt_bootstrap, "_qt_importable", return_value=True):
            layout = Layout(Path(d))
            (qt_bootstrap.browser_graphical.workspace(layout) / "packages").mkdir(parents=True)
            env = qt_bootstrap.prepare(layout, log=lambda s: None)
            self.assertIn(str(qt_bootstrap.browser_graphical.workspace(layout) / "packages"), env["PYTHONPATH"])
            install.assert_not_called()

    def test_missing_qt_triggers_user_directory_installer(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(qt_bootstrap, "_system_qt_available", return_value=False), \
                mock.patch.object(qt_bootstrap, "_install") as install:
            layout = Layout(Path(d))
            qt_bootstrap.prepare(layout, log=lambda s: None)
            install.assert_called_once()
            self.assertEqual(install.call_args.args[0], layout)

    def test_failed_install_keeps_user_directory_unmodified(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(qt_bootstrap.flatpak_exp, "_run_logged", return_value=1):
            layout = Layout(Path(d))
            with self.assertRaises(LauncherError):
                qt_bootstrap._install(layout, log=lambda s: None)
            self.assertFalse((layout.main_dir / "experimental" / "qt" / "packages").exists())

    def test_qt_is_primary_when_it_starts(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(qt_bootstrap, "launch", return_value=0) as launch, \
                mock.patch("techlauncher.gui.run") as legacy:
            layout = Layout(Path(d))
            self.assertEqual(cli.cmd_gui(None, layout), 0)
            launch.assert_called_once()
            legacy.assert_not_called()

    def test_qt_process_receives_existing_launcher_directory(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(qt_bootstrap, "prepare", return_value={}) as prepare, \
                mock.patch.object(qt_bootstrap.subprocess, "call", return_value=0) as run:
            layout = Layout(Path(d))
            self.assertEqual(qt_bootstrap.launch(layout, log=lambda s: None), 0)
            self.assertIn("techlauncher.qt_interface", run.call_args.args[0])
            self.assertEqual(run.call_args.args[0][-2:], ["--main-dir", str(layout.main_dir)])
            prepare.assert_called_once()

    def test_failed_qt_process_opens_fallback(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(qt_bootstrap, "launch", return_value=1), \
                mock.patch("techlauncher.gui.run", return_value=0) as legacy:
            layout = Layout(Path(d))
            self.assertEqual(cli.cmd_gui(None, layout), 0)
            legacy.assert_called_once_with(layout)

    def test_failed_install_keeps_legacy_interface_available(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(qt_bootstrap, "launch", side_effect=LauncherError("offline")), \
                mock.patch("techlauncher.gui.run", return_value=0) as legacy:
            layout = Layout(Path(d))
            self.assertEqual(cli.cmd_gui(None, layout), 0)
            legacy.assert_called_once_with(layout)

    def test_explicit_legacy_mode_does_not_start_qt(self):
        from argparse import Namespace
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(qt_bootstrap, "launch") as launch, \
                mock.patch("techlauncher.gui.run", return_value=0) as legacy:
            layout = Layout(Path(d))
            self.assertEqual(cli.cmd_gui(Namespace(legacy=True), layout), 0)
            launch.assert_not_called()
            legacy.assert_called_once_with(layout)
