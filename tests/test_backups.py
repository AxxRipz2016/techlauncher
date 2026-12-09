import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from techlauncher import LauncherError, backups
from techlauncher.paths import Layout


class SavesTest(unittest.TestCase):
    def test_roundtrip_preserves_previous_saves(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            saves = root / "saves"
            (saves / "world").mkdir(parents=True)
            (saves / "world" / "level.dat").write_bytes(b"old world")
            archive = root / "backup.zip"
            backups.backup_saves(saves, archive, "minecraft")
            (saves / "world" / "level.dat").write_bytes(b"new world")
            previous = backups.restore_saves(archive, saves, "minecraft")
            self.assertEqual((saves / "world" / "level.dat").read_bytes(), b"old world")
            self.assertEqual((previous / "world" / "level.dat").read_bytes(), b"new world")

    def test_invalid_archive_does_not_replace_saves(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            saves = root / "Saves"
            saves.mkdir()
            (saves / "save.txt").write_text("keep")
            archive = root / "bad.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr(backups.MARKER, json.dumps({"format": 1, "game": "scp"}))
                zf.writestr("saves/", "")
                zf.writestr("saves/../../escape", "bad")
            with self.assertRaises(LauncherError):
                backups.restore_saves(archive, saves, "scp")
            self.assertEqual((saves / "save.txt").read_text(), "keep")
            self.assertFalse((root / "escape").exists())

    def test_install_mod_does_not_overwrite(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            jar = root / "mod.jar"
            with zipfile.ZipFile(jar, "w") as zf:
                zf.writestr("mod.json", "{}")
            target = backups.install_mod(jar, root / "mods")
            with self.assertRaises(LauncherError):
                backups.install_mod(jar, root / "mods")
            self.assertEqual(target.read_bytes(), jar.read_bytes())

    def test_transfer_between_computers_and_preserve_existing(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            original, destination = Layout(root / "first"), Layout(root / "second")
            (original.mc_game / "saves" / "world").mkdir(parents=True)
            (original.mc_game / "saves" / "world" / "level.dat").write_bytes(b"my world")
            (original.scp_instances / "my-scp" / "Saves").mkdir(parents=True)
            (original.scp_instances / "my-scp" / "Saves" / "save.txt").write_bytes(b"my save")
            original.accounts_file.write_text("secret")
            original.settings_file.write_text('{"ram": 2048}')
            archive = root / "transfer.zip"
            backups.create_transfer(original, archive)
            with zipfile.ZipFile(archive) as zf:
                self.assertNotIn("data/accounts.json", zf.namelist())
            (destination.mc_game / "saves").mkdir(parents=True)
            (destination.mc_game / "saves" / "old.txt").write_text("old")
            previous = backups.restore_transfer(destination, archive)
            self.assertEqual((destination.mc_game / "saves" / "world" / "level.dat").read_bytes(), b"my world")
            self.assertEqual((destination.scp_instances / "my-scp" / "Saves" / "save.txt").read_bytes(), b"my save")
            self.assertEqual((previous[0] / "saves" / "old.txt").read_text(), "old")
            self.assertFalse(destination.accounts_file.exists())

    def test_transfer_rejects_traversal_without_replacing_data(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            layout = Layout(root / "launcher")
            layout.mc_game.mkdir(parents=True)
            (layout.mc_game / "existing.txt").write_text("keep")
            path = root / "bad.zip"
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr(backups.PORTABLE_MARKER, json.dumps({"format": 1, "components": ["minecraft/game"]}))
                zf.writestr("data/minecraft/game/../../escape", "bad")
            with self.assertRaises(LauncherError):
                backups.restore_transfer(layout, path)
            self.assertEqual((layout.mc_game / "existing.txt").read_text(), "keep")
            self.assertFalse((root / "escape").exists())

    def test_legacy_full_archive_without_mode_is_restored(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            path = root / "old.zip"
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr(backups.PORTABLE_MARKER, json.dumps({"format": 1, "components": ["minecraft/game"]}))
                zf.writestr("data/minecraft/game/saves/world/level.dat", b"old backup")
            layout = Layout(root / "launcher")
            backups.restore_transfer(layout, path)
            self.assertEqual((layout.mc_game / "saves" / "world" / "level.dat").read_bytes(), b"old backup")

    def test_transfer_rolls_back_if_install_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src, dst = Layout(root / "src"), Layout(root / "dst")
            src.mc_game.mkdir(parents=True)
            (src.mc_game / "data").write_text("new")
            dst.mc_game.mkdir(parents=True)
            (dst.mc_game / "data").write_text("old")
            archive = root / "transfer.zip"
            backups.create_transfer(src, archive)
            original_rename = Path.rename
            def rename(path, target):
                if path.name == "game" and ".techlauncher-transfer-" in str(path):
                    raise OSError("simulated failure")
                return original_rename(path, target)
            with mock.patch.object(Path, "rename", rename):
                with self.assertRaises(OSError):
                    backups.restore_transfer(dst, archive)
            self.assertEqual((dst.mc_game / "data").read_text(), "old")
