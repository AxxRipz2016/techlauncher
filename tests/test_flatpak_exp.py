import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from techlauncher import LauncherError, flatpak_exp
from techlauncher.paths import Layout


class FlatpakExperimentTest(unittest.TestCase):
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
