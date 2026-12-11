import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from techlauncher import LauncherError, flatpak_exp
from techlauncher.paths import Layout


class FlatpakExperimentTest(unittest.TestCase):
    def test_logged_command_emits_output_before_process_exits(self):
        seen = threading.Event()
        release = threading.Event()
        result = []
        def log(message):
            if "ready" in message:
                seen.set()
                release.wait(5)
        def execute():
            result.append(flatpak_exp._run_logged(
                [sys.executable, "-u", "-c", "import time; print('ready', flush=True); time.sleep(1)"],
                dict(os.environ), 5, log))
        thread = threading.Thread(target=execute)
        thread.start()
        self.assertTrue(seen.wait(3))
        self.assertTrue(thread.is_alive())
        release.set()
        thread.join(6)
        self.assertEqual(result, [0])

    def test_isolated_environment_keeps_host_unchanged(self):
        with tempfile.TemporaryDirectory() as d:
            layout = Layout(Path(d))
            before = dict(os.environ)
            env = flatpak_exp.environment(layout)
            self.assertEqual(os.environ, before)
            for name in ("HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME",
                         "FLATPAK_USER_DIR", "FLATPAK_SYSTEM_DIR"):
                self.assertIsNotNone(Path(env[name]).relative_to(flatpak_exp.workspace(layout)))

    def test_unsupported_platform_reports_reason(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "win32"):
            checks = flatpak_exp.diagnose(Layout(Path(d)))
            self.assertEqual(checks[0].status, "FAIL")
            with self.assertRaises(LauncherError):
                flatpak_exp.obs(Layout(Path(d)), "run")

    def test_install_commands_use_user_flag_and_isolated_paths(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp, "find_binary", return_value="/some/flatpak"), \
                mock.patch.object(flatpak_exp.subprocess, "run") as run:
            run.return_value.returncode = 0
            layout = Layout(Path(d))
            flatpak_exp.obs(layout, "install", log=lambda s: None)
            calls = run.call_args_list
            self.assertEqual(len(calls), 2)
            self.assertTrue(all("--user" in c.args[0] for c in calls))
            self.assertIn(flatpak_exp.OBS_ID, calls[-1].args[0])
            self.assertEqual(calls[0].kwargs["env"]["FLATPAK_USER_DIR"],
                             str(flatpak_exp.workspace(layout) / "installation"))

    def test_telegram_install_uses_telegram_app_id(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp, "find_binary", return_value="/some/flatpak"), \
                mock.patch.object(flatpak_exp.subprocess, "run") as run:
            run.return_value.returncode = 0
            flatpak_exp.app(Layout(Path(d)), flatpak_exp.TELEGRAM_ID, "install", log=lambda s: None)
            self.assertIn("org.telegram.desktop", run.call_args_list[-1].args[0])

    def test_catalog_accepts_flathub_id_and_rejects_flags(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp, "find_binary", return_value="/some/flatpak"), \
                mock.patch.object(flatpak_exp.subprocess, "run") as run:
            run.return_value.returncode = 0
            flatpak_exp.app(Layout(Path(d)), "org.videolan.VLC", "install", log=lambda s: None)
            self.assertIn("org.videolan.VLC", run.call_args_list[-1].args[0])
            run.reset_mock()
            with self.assertRaises(LauncherError):
                flatpak_exp.app(Layout(Path(d)), "--system", "install", log=lambda s: None)
            run.assert_not_called()

    def test_telegram_proxy_uses_local_socks_link(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp, "find_binary", return_value="/some/flatpak"), \
                mock.patch.object(flatpak_exp.subprocess, "run") as run:
            run.return_value.returncode = 0
            flatpak_exp.app(Layout(Path(d)), flatpak_exp.TELEGRAM_ID, "run", log=lambda s: None,
                            telegram_proxy_port=12334)
            self.assertEqual(run.call_args.args[0][-2:],
                             ["--", "tg://socks?server=127.0.0.1&port=12334"])

    def test_telegram_proxy_port_is_validated(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp, "find_binary", return_value="/some/flatpak"), \
                mock.patch.object(flatpak_exp.subprocess, "run") as run:
            with self.assertRaises(LauncherError):
                flatpak_exp.app(Layout(Path(d)), flatpak_exp.TELEGRAM_ID, "run", telegram_proxy_port=70000)
            run.assert_not_called()

    def test_failed_command_reports_exit_code(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp, "find_binary", return_value="/some/flatpak"), \
                mock.patch.object(flatpak_exp.subprocess, "run") as run:
            run.return_value.returncode = 9
            with self.assertRaisesRegex(LauncherError, "9"):
                flatpak_exp.obs(Layout(Path(d)), "install", log=lambda s: None)

    def test_namespace_failure_is_reported_without_claiming_cause(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp, "find_binary", return_value=None), \
                mock.patch.object(flatpak_exp.ctypes.util, "find_library", return_value=None), \
                mock.patch.object(flatpak_exp.shutil, "which", side_effect=lambda n, **kwargs: "/usr/bin/unshare" if n == "unshare" else None), \
                mock.patch.object(flatpak_exp, "_run", return_value=(1, "unshare: Operation not permitted")):
            checks = flatpak_exp.diagnose(Layout(Path(d)))
            namespace = next(c for c in checks if c.title == "User namespaces")
            self.assertEqual(namespace.status, "WARN")
            self.assertIn("Operation not permitted", namespace.detail)

    def test_inspect_rpm_does_not_install(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp.shutil, "which", return_value="/usr/bin/rpm"), \
                mock.patch.object(flatpak_exp, "_run", return_value=(0, "verified")) as run:
            path = Path(d) / "flatpak.rpm"
            path.write_bytes(b"not executed")
            checks = flatpak_exp.inspect_rpm(path)
            self.assertEqual(checks[0].status, "OK")
            for call in run.call_args_list:
                command = call.args[0]
                self.assertNotIn("-i", command)
                self.assertNotIn("--install", command)

    def test_prepare_rejects_untrusted_signature_without_extracting(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp.platform, "machine", return_value="x86_64"), \
                mock.patch.object(flatpak_exp.shutil, "which", return_value="/usr/bin/tool"), \
                mock.patch.object(flatpak_exp.urllib.request, "urlopen") as download, \
                mock.patch.object(flatpak_exp, "_run", return_value=(0, "Header V4 RSA Signature: NOKEY")), \
                mock.patch.object(flatpak_exp.subprocess, "run") as run:
            download.return_value.__enter__.return_value.read.side_effect = [b"rpm", b""]
            with self.assertRaisesRegex(LauncherError, "подписи"):
                flatpak_exp.prepare_redos(Layout(Path(d)), log=lambda s: None)
            run.assert_not_called()
            self.assertFalse((flatpak_exp.workspace(Layout(Path(d))) / "redos-prefix").exists())

    def test_failed_preparation_keeps_existing_prefix(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(sys, "platform", "linux"), \
                mock.patch.object(flatpak_exp.platform, "machine", return_value="x86_64"), \
                mock.patch.object(flatpak_exp.shutil, "which", return_value="/usr/bin/tool"), \
                mock.patch.object(flatpak_exp.urllib.request, "urlopen", side_effect=OSError("network")):
            layout = Layout(Path(d))
            marker = flatpak_exp.workspace(layout) / "redos-prefix" / "marker"
            marker.parent.mkdir(parents=True)
            marker.write_text("kept")
            with self.assertRaises(LauncherError):
                flatpak_exp.prepare_redos(layout, log=lambda s: None)
            self.assertEqual(marker.read_text(), "kept")
