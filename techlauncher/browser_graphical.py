"""Отдельный Qt WebEngine, установленный только в каталог лаунчера."""

import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from . import LauncherError, flatpak_exp

PACKAGES = ("PyQt6==6.8.1", "PyQt6-WebEngine==6.8.0",
            "PyQt6-Qt6==6.8.2", "PyQt6-WebEngine-Qt6==6.8.2")


def workspace(layout):
    return layout.main_dir / "experimental" / "browser"


def environment(layout, package_dir=None):
    env = dict(os.environ)
    app_dir = Path(__file__).resolve().parent.parent
    package_dir = package_dir or workspace(layout) / "packages"
    paths = [str(package_dir), str(app_dir)]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def install(layout, log=print):
    root = workspace(layout)
    root.mkdir(parents=True, exist_ok=True)
    target = root / "packages"
    if target.exists():
        raise LauncherError("Компоненты браузера уже подготовлены. Попробуйте открыть графический браузер.")
    try:
        with tempfile.TemporaryDirectory(prefix="prepare-", dir=str(root)) as name:
            staging = Path(name) / "packages"
            command = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                       "--no-cache-dir", "--only-binary=:all:", "--ignore-installed", "--index-url",
                       "https://pypi.org/simple", "--target", str(staging), *PACKAGES]
            log("Загрузка компонентов Qt WebEngine из PyPI в папку лаунчера; это может занять время.")
            status = flatpak_exp._run_logged(command, dict(os.environ), 1800, log)
            if status:
                raise LauncherError(f"Не удалось установить компоненты браузера (код {status}). Проверьте pip и журнал.")
            check = subprocess.run([sys.executable, "-c", "from PyQt6.QtWebEngineWidgets import QWebEngineView"],
                                   env=environment(layout, staging), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   timeout=60)
            if check.returncode:
                raise LauncherError("Компоненты браузера несовместимы с этим компьютером: " +
                                    check.stdout.decode("utf-8", errors="replace")[-2500:])
            staging.rename(target)
    except LauncherError:
        raise
    except (OSError, subprocess.SubprocessError) as e:
        raise LauncherError(f"Не удалось подготовить графический браузер: {e}") from None


def socks_available(port):
    if not isinstance(port, int) or not 1 <= port <= 65535:
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1) as conn:
            conn.sendall(b"\x05\x01\x00")
            response = b""
            while len(response) < 2:
                part = conn.recv(2 - len(response))
                if not part:
                    return False
                response += part
            return response == b"\x05\x00"
    except OSError:
        return False


def run(layout, log=print, proxy_port=12334):
    packages = workspace(layout) / "packages"
    if not packages.is_dir():
        raise LauncherError("Сначала нажмите «Установить графический движок».")
    env = environment(layout)
    use_proxy = socks_available(proxy_port)
    if use_proxy:
        flags = env.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        env["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + f" --proxy-server=socks5://127.0.0.1:{proxy_port}").strip()
        log(f"Обнаружен SOCKS5 на 127.0.0.1:{proxy_port}; браузер попробует использовать его.")
    else:
        log("Локальный SOCKS5 не обнаружен; браузер использует обычные сетевые настройки.")
    cmd = [sys.executable, "-m", "techlauncher.browser_webengine", str(workspace(layout) / "profile"),
           f"SOCKS5 127.0.0.1:{proxy_port}" if use_proxy else "обычная сеть"]
    try:
        status = flatpak_exp._run_logged(cmd, env, None, log)
    except OSError as e:
        raise LauncherError(f"Не удалось запустить графический браузер: {e}") from None
    if status:
        raise LauncherError(f"Графический браузер завершился с кодом {status}; подробности в журнале.")
