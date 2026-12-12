"""Подготовка Qt в пользовательском каталоге для перехода на новый интерфейс."""

import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from . import LauncherError, browser_graphical, flatpak_exp

PACKAGES = ("PyQt6==6.8.1", "PyQt6-Qt6==6.8.2")


def _system_qt_available():
    try:
        if importlib.util.find_spec("PyQt6.QtWidgets") is None:
            return False
        check = subprocess.run([sys.executable, "-c", "from PyQt6.QtWidgets import QApplication; from PyQt6.QtNetwork import QNetworkAccessManager"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
        return check.returncode == 0
    except (ModuleNotFoundError, ValueError, OSError, subprocess.SubprocessError):
        return False


def _qt_importable(env):
    try:
        check = subprocess.run([sys.executable, "-c", "from PyQt6.QtWidgets import QApplication; from PyQt6.QtNetwork import QNetworkAccessManager"],
                               env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=20)
        return check.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _install(layout, log):
    root = layout.main_dir / "experimental" / "qt"
    root.mkdir(parents=True, exist_ok=True)
    target = root / "packages"
    if target.exists():
        raise LauncherError("Папка компонентов Qt уже существует, но не распознана; она не изменена")
    try:
        with tempfile.TemporaryDirectory(prefix="prepare-", dir=str(root)) as name:
            staging = Path(name) / "packages"
            command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                       "--no-cache-dir", "--only-binary=:all:", "--ignore-installed", "--index-url",
                       "https://pypi.org/simple", "--target", str(staging), *PACKAGES]
            status = flatpak_exp._run_logged(command, dict(os.environ), 1800, log)
            if status:
                raise LauncherError(f"Не удалось установить Qt (код {status}); проверьте pip и журнал")
            env = browser_graphical.environment(layout, staging)
            check = subprocess.run([sys.executable, "-c", "from PyQt6.QtWidgets import QApplication; from PyQt6.QtNetwork import QNetworkAccessManager"],
                                   env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
            if check.returncode:
                raise LauncherError("Компоненты Qt несовместимы с этим компьютером: " + check.stdout.decode("utf-8", errors="replace")[-2500:])
            staging.rename(target)
    except LauncherError:
        raise
    except (OSError, subprocess.SubprocessError) as e:
        raise LauncherError(f"Не удалось подготовить Qt: {e}") from None


def prepare(layout, log=print):
    """Использует готовый Qt или готовит проверяемые пакеты без системной установки."""
    for packages in (browser_graphical.workspace(layout) / "packages", layout.main_dir / "experimental" / "qt" / "packages"):
        if packages.is_dir():
            env = browser_graphical.environment(layout, packages)
            if _qt_importable(env):
                return env
            log(f"Компоненты Qt в {packages} не загружаются; ищу другой вариант.")
    if _system_qt_available():
        return dict(os.environ)
    if sys.version_info < (3, 9):
        raise LauncherError("Для Qt нужен Python 3.9 или новее. Текущий интерфейс останется доступен.")
    log("Qt не найден. Подготавливаю компоненты в отдельной папке лаунчера.")
    _install(layout, log)
    return browser_graphical.environment(layout, layout.main_dir / "experimental" / "qt" / "packages")


def launch(layout, log=print):
    """Запускает Qt отдельным процессом и возвращает его код завершения."""
    env = prepare(layout, log)
    project = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = os.pathsep.join([project] + ([env["PYTHONPATH"]] if env.get("PYTHONPATH") else []))
    try:
        return subprocess.call([sys.executable, "-m", "techlauncher.qt_interface", "--main-dir", str(layout.main_dir)], env=env)
    except OSError as e:
        raise LauncherError(f"Не удалось запустить Qt: {e}") from None
