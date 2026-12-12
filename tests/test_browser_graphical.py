import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from techlauncher import LauncherError, browser_graphical
from techlauncher.paths import Layout


class BrowserGraphicalTest(unittest.TestCase):
    def test_failed_install_keeps_no_partial_packages(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(browser_graphical.flatpak_exp, "_run_logged", return_value=1) as run:
            layout = Layout(Path(d))
            with self.assertRaises(LauncherError):
                browser_graphical.install(layout, log=lambda s: None)
            self.assertFalse((browser_graphical.workspace(layout) / "packages").exists())
            command = run.call_args.args[0]
            self.assertIn("--target", command)
            self.assertNotIn("--user", command)
            self.assertNotIn("--no-sandbox", command)

    def test_run_requires_local_engine(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(LauncherError, "Установить"):
                browser_graphical.run(Layout(Path(d)), log=lambda s: None)

    def test_engine_check_failure_preserves_existing_target(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(browser_graphical.flatpak_exp, "_run_logged", return_value=0), \
                mock.patch.object(browser_graphical.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, b"missing library")):
            layout = Layout(Path(d))
            with self.assertRaisesRegex(LauncherError, "missing library"):
                browser_graphical.install(layout, log=lambda s: None)
            self.assertFalse((browser_graphical.workspace(layout) / "packages").exists())

    def test_proxy_is_scoped_to_child_browser(self):
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(browser_graphical, "socks_available", return_value=True), \
                mock.patch.object(browser_graphical.flatpak_exp, "_run_logged", return_value=0) as run:
            layout = Layout(Path(d))
            (browser_graphical.workspace(layout) / "packages").mkdir(parents=True)
            before = dict(__import__("os").environ)
            browser_graphical.run(layout, log=lambda s: None, proxy_port=12334)
            env = run.call_args.args[1]
            self.assertIn("--proxy-server=socks5://127.0.0.1:12334", env["QTWEBENGINE_CHROMIUM_FLAGS"])
            self.assertEqual(dict(__import__("os").environ), before)

    def test_socks_probe_checks_protocol(self):
        with mock.patch.object(browser_graphical.socket, "create_connection") as create:
            connection = create.return_value.__enter__.return_value
            connection.recv.side_effect = [b"\x05", b"\x00"]
            self.assertTrue(browser_graphical.socks_available(12334))
            connection.sendall.assert_called_once_with(b"\x05\x01\x00")
            create.assert_called_once_with(("127.0.0.1", 12334), timeout=1)
