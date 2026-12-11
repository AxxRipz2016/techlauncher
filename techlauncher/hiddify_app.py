"""Отдельная пользовательская копия Hiddify AppImage без системной установки."""

import hashlib
import os
import platform
import subprocess
import sys
import secrets
import urllib.request
from pathlib import Path

from . import LauncherError

VERSION = "v5.9.15"
URL = "https://github.com/hiddify/hiddify-app/releases/download/v5.9.15/Hiddify-Linux-x64.AppImage"
SHA256 = "07e6565e8479a6789ca6456924a91ce886e7167f83864f0ba20bc328e9b6e4cb"


def binary(layout):
    return layout.main_dir / "experimental" / "hiddify" / "Hiddify-Linux-x64.AppImage"


def install(layout, log=print):
    if not sys.platform.startswith("linux") or platform.machine() != "x86_64":
        raise LauncherError("Hiddify AppImage доступен здесь только для Linux x86_64")
    target = binary(layout)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        log("Загрузка Hiddify " + VERSION + " из официального GitHub")
        temporary = target.parent / (".hiddify-" + secrets.token_hex(16))
        fd = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
        digest = hashlib.sha256()
        request = urllib.request.Request(URL, headers={"User-Agent": "TechLauncher"})
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(request, timeout=60) as response:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                out.write(chunk)
        if digest.hexdigest() != SHA256:
            raise LauncherError("Контрольная сумма Hiddify не совпала; файл не установлен")
        os.replace(str(temporary), str(target))
        log("Hiddify скачан и проверен")
    except LauncherError:
        raise
    except OSError as e:
        raise LauncherError(f"Не удалось скачать Hiddify: {e}") from None
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def run(layout, log=print):
    if not sys.platform.startswith("linux"):
        raise LauncherError("Hiddify доступен здесь только на Linux")
    target = binary(layout)
    if not target.is_file():
        raise LauncherError("Сначала установите Hiddify в каталоге")
    log("Запуск Hiddify; для подключения нужен профиль или подписка")
    try:
        result = subprocess.run([str(target), "--appimage-extract-and-run"], stdin=subprocess.DEVNULL)
    except OSError as e:
        raise LauncherError(f"Не удалось запустить Hiddify: {e}") from None
    if result.returncode:
        raise LauncherError(f"Hiddify завершился с кодом {result.returncode}; проверьте совместимость AppImage")
