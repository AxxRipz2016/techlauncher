import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

QT_AVAILABLE = importlib.util.find_spec("PyQt6") is not None


@unittest.skipUnless(QT_AVAILABLE and (os.name == "nt" or os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
                     "Qt или графический сеанс недоступны")
class QtFrontendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from techlauncher import qt_interface
        from techlauncher.paths import Layout
        self.module = qt_interface
        self.tmp = tempfile.TemporaryDirectory()
        self.initial_task = mock.patch.object(qt_interface.Launcher, "task")
        self.initial_task.start()
        self.icons = mock.patch.object(qt_interface, "load_icon")
        self.icons.start()
        self.window = qt_interface.Launcher(Layout(Path(self.tmp.name)))

    def tearDown(self):
        self.window.close()
        self.icons.stop()
        self.initial_task.stop()
        self.tmp.cleanup()

    def test_six_primary_pages_exist_without_tk(self):
        self.assertEqual(self.window.stack.count(), 6)
        for index in range(6):
            self.window.select(index)
            self.assertEqual(self.window.stack.currentIndex(), index)

    def test_minecraft_uses_existing_backend(self):
        self.window.mc_nick.setText("Tester")
        self.window.mc_version.setCurrentText("1.20.1")
        process = mock.Mock()
        with mock.patch.object(self.module.mc_auth, "offline", return_value="account") as offline, \
                mock.patch.object(self.module.mc_launch, "prepare", return_value="prepared") as prepare, \
                mock.patch.object(self.module.mc_launch, "start", return_value=process) as start, \
                mock.patch.object(self.window, "_watch") as watch:
            self.window._mc_play()
            work = self.window.task.call_args.args[1]
            work()
        offline.assert_called_once_with("Tester")
        self.assertEqual(prepare.call_args.args[1], "1.20.1")
        self.assertEqual(start.call_args.args[1:3], ("prepared", "account"))
        watch.assert_called_once_with(process, "Minecraft", True)

    def test_arbitrary_flathub_install_uses_shared_backend(self):
        with mock.patch.object(self.module.flatpak_exp, "find_binary", return_value="flatpak"), \
                mock.patch.object(self.module.flatpak_exp, "app") as run:
            self.window._flatpak("org.videolan.VLC", "VLC", "install")
            self.window.task.call_args.args[1]()
            self.assertEqual(run.call_args.args[1:3], ("org.videolan.VLC", "install"))

    def test_scp_start_preserves_resolution_and_wine_backend(self):
        self.window.scp_instance.addItem("vanilla")
        self.window.scp_instance.setCurrentText("vanilla")
        self.window.scp_resolution.setCurrentText("1280x720")
        process = mock.Mock()
        with mock.patch.object(self.module.wine, "needs_wine", return_value=False), \
                mock.patch.object(self.module.scpcb, "get_instance", return_value="instance"), \
                mock.patch.object(self.module.scpcb, "start", return_value=process) as start, \
                mock.patch.object(self.window, "_watch") as watch:
            self.window._scp_play()
            self.window.task.call_args.args[1]()
        self.assertEqual(start.call_args.kwargs["resolution"], (1280, 720))
        watch.assert_called_once_with(process, "SCP:CB")

    def test_personal_server_quick_backup_uses_existing_backend(self):
        client = mock.Mock()
        self.window.personal_client = client
        self.window.backup_mode.setCurrentIndex(0)
        with mock.patch.object(self.module.personal_sync, "save") as save:
            self.window._server_transfer(False)
            self.window.task.call_args.args[1]()
        save.assert_called_once_with(client, self.window.layout, "quick")
