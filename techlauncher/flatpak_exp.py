"""Экспериментальный Flatpak: проверки и отдельная пользовательская установка.

Ничего не устанавливает в систему и не меняет параметры ядра. Экспериментально
извлекает проверенные RPM в отдельный префикс или использует готовую сборку.
Приложения ставятся только в отдельный FLATPAK_USER_DIR.
"""

from __future__ import annotations

import ctypes.util
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import codecs
import urllib.request
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from . import LauncherError
from .paths import Layout

OBS_ID = "com.obsproject.Studio"
TELEGRAM_ID = "org.telegram.desktop"
FLATHUB = "https://dl.flathub.org/repo/flathub.flatpakrepo"
REDOS_RPMS = (
    "https://mirror.yandex.ru/redos/8.0/x86_64/updates/flatpak-1.18.4-1.red80.x86_64.rpm",
    "https://mirror.yandex.ru/redos/8.0/x86_64/updates/flatpak-libs-1.18.4-1.red80.x86_64.rpm",
    "https://mirror.yandex.ru/redos/8.0/x86_64/updates/malcontent-libs-0.12.0-2.red80.x86_64.rpm",
    "https://mirror.yandex.ru/redos/8.0/x86_64/os/ostree-libs-2022.6-2.red80.x86_64.rpm",
)


@dataclass
class Check:
    status: str
    title: str
    detail: str


def workspace(layout: Layout) -> Path:
    return layout.main_dir / "experimental" / "flatpak"


def prepare_redos(layout: Layout, log=print) -> Path:
    """Download trusted RED OS RPMs and extract them into an isolated prefix."""
    if not sys.platform.startswith("linux") or platform.machine() != "x86_64":
        raise LauncherError("Подготовка RPM доступна только на Linux x86_64 (РЕД ОС 8)")
    missing = [name for name in ("rpm", "rpm2cpio", "cpio") if not shutil.which(name)]
    if missing:
        raise LauncherError("Для подготовки нужны команды: " + ", ".join(missing) + ". Без них распаковка недоступна.")
    root = workspace(layout)
    root.mkdir(parents=True, exist_ok=True)
    target = root / "redos-prefix"
    try:
        with tempfile.TemporaryDirectory(prefix="prepare-", dir=str(root)) as tmp:
            temp = Path(tmp)
            prefix = temp / "prefix"
            prefix.mkdir()
            for url in REDOS_RPMS:
                path = temp / url.rsplit("/", 1)[-1]
                log("Загрузка: " + url)
                with urllib.request.urlopen(url, timeout=60) as response, path.open("wb") as out:
                    shutil.copyfileobj(response, out)
                code, verification = _run(["rpm", "-Kv", str(path)], timeout=60)
                log(verification)
                if code != 0 or re.search(r"NOKEY|NOT OK|NOTTRUSTED|BAD", verification, re.I) or not re.search(r"signature[^\n]*:\s*OK\b", verification, re.I):
                    raise LauncherError("RPM не прошёл проверку доверенной цифровой подписи. "
                                        "Проверьте установленные ключи РЕД ОС; пакет не распакован.\n" + verification)
                log("Извлечение: " + path.name)
                with tempfile.TemporaryFile() as archive:
                    unpack = subprocess.run(["rpm2cpio", str(path)], stdout=archive, stderr=subprocess.PIPE, timeout=120)
                    if unpack.returncode:
                        raise LauncherError("rpm2cpio: " + unpack.stderr.decode(errors="replace"))
                    archive.seek(0)
                    listing = subprocess.run(["cpio", "-it"], stdin=archive, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
                    if listing.returncode:
                        raise LauncherError("Не удалось прочитать содержимое RPM: " + listing.stderr.decode(errors="replace"))
                    for entry in listing.stdout.decode(errors="replace").splitlines():
                        if entry.startswith("/") or ".." in Path(entry).parts:
                            raise LauncherError("Небезопасный путь в RPM: " + entry)
                    archive.seek(0)
                    extracted = subprocess.run(["cpio", "-id", "--no-absolute-filenames", "--no-preserve-owner"],
                                               stdin=archive, cwd=str(prefix), stdout=subprocess.PIPE,
                                               stderr=subprocess.PIPE, timeout=120)
                    if extracted.returncode:
                        raise LauncherError("Ошибка извлечения RPM: " + extracted.stderr.decode(errors="replace"))
            backup = None
            if target.exists():
                backup = root / ("redos-prefix-backup-" + uuid.uuid4().hex)
                target.rename(backup)
            try:
                prefix.rename(target)
            except OSError:
                if backup is not None:
                    backup.rename(target)
                raise
            if backup is not None:
                log(f"Предыдущая версия сохранена: {backup}")
    except LauncherError:
        raise
    except (OSError, subprocess.SubprocessError) as e:
        raise LauncherError(f"Не удалось подготовить Flatpak: {e}") from None
    return target


def environment(layout: Layout, prefix: Optional[Path] = None) -> dict:
    """Окружение только дочернего процесса; конфигурация пользователя изолирована."""
    root = workspace(layout)
    env = dict(os.environ)
    env.update({"HOME": str(root / "home"), "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_CACHE_HOME": str(root / "cache"), "XDG_DATA_HOME": str(root / "data"),
                "FLATPAK_USER_DIR": str(root / "installation"),
                "FLATPAK_SYSTEM_DIR": str(root / "no-system-installation")})
    if prefix is not None:
        prefix = Path(prefix).expanduser().resolve()
        directories = [prefix / "lib64", prefix / "lib", prefix / "usr" / "lib64", prefix / "usr" / "lib"]
        libs = [str(p) for p in directories if p.is_dir()]
        if libs:
            env["LD_LIBRARY_PATH"] = os.pathsep.join(libs + ([env["LD_LIBRARY_PATH"]] if env.get("LD_LIBRARY_PATH") else []))
        bins = [str(p) for p in (prefix / "bin", prefix / "usr" / "bin") if p.is_dir()]
        env["PATH"] = os.pathsep.join(bins + [env.get("PATH", "")])
        data = [str(p) for p in (prefix / "share", prefix / "usr" / "share") if p.is_dir()]
        if data:
            env["XDG_DATA_DIRS"] = os.pathsep.join(data + [env.get("XDG_DATA_DIRS", "/usr/local/share:/usr/share")])
    return env


def find_binary(prefix: Optional[Path] = None) -> Optional[str]:
    if prefix is not None:
        for path in (prefix / "bin" / "flatpak", prefix / "usr" / "bin" / "flatpak"):
            if path.is_file() and os.access(str(path), os.X_OK):
                return str(path.resolve())
        return None
    return shutil.which("flatpak")


def _run(args, env=None, timeout=15) -> Tuple[Optional[int], str]:
    try:
        result = subprocess.run(args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, universal_newlines=True, errors="replace", timeout=timeout)
        return result.returncode, result.stdout.strip()[-3000:]
    except subprocess.TimeoutExpired:
        return None, f"превышено время ожидания ({timeout} с)"
    except OSError as e:
        return None, str(e)


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return "недоступно"


def diagnose(layout: Layout, prefix: Optional[Path] = None) -> List[Check]:
    if not sys.platform.startswith("linux"):
        return [Check("FAIL", "Платформа", f"{platform.system()}: эксперимент работает только на Linux")]
    result = [Check("INFO", "Система", f"{platform.platform()}, {platform.machine()}")]
    binary = find_binary(prefix)
    env = environment(layout, prefix)
    if binary:
        code, output = _run([binary, "--version"], env)
        result.append(Check("OK" if code == 0 else "FAIL", "Flatpak", f"{binary}: {output or 'нет вывода'}"))
        if code != 0 and shutil.which("ldd"):
            ldd_code, ldd_output = _run(["ldd", binary], env)
            missing = [line.strip() for line in ldd_output.splitlines() if "not found" in line]
            if missing:
                result.append(Check("FAIL", "Недостающие библиотеки", "; ".join(missing)))
            elif ldd_code:
                result.append(Check("WARN", "Проверка библиотек", ldd_output or f"код {ldd_code}"))
    else:
        result.append(Check("FAIL", "Flatpak", "не найден; укажите --prefix с локальной сборкой или подготовленными RPM"))
    for lib, label in (("glib-2.0", "GLib"), ("ostree-1", "OSTree")):
        found = ctypes.util.find_library(lib)
        local = []
        if prefix:
            for d in (prefix / "lib", prefix / "lib64", prefix / "usr/lib", prefix / "usr/lib64"):
                local.extend(d.glob("lib" + lib + ".so*"))
        result.append(Check("OK" if found or local else "WARN", label,
                            str(local[0]) if local else (found or "библиотека не найдена; нужны совместимые зависимости")))
    session = os.environ.get("DBUS_SESSION_BUS_ADDRESS")
    if session and shutil.which("dbus-send"):
        code, output = _run(["dbus-send", "--session", "--print-reply", "--dest=org.freedesktop.DBus",
                             "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames"], timeout=8)
        result.append(Check("OK" if code == 0 else "FAIL", "D-Bus", "сеанс отвечает" if code == 0 else output or "ошибка соединения"))
    else:
        result.append(Check("WARN", "D-Bus", "нет DBUS_SESSION_BUS_ADDRESS или dbus-send; работоспособность не проверена"))
    result.append(Check("INFO", "Лимит user namespaces", _read("/proc/sys/user/max_user_namespaces")))
    result.append(Check("INFO", "unprivileged_userns_clone", _read("/proc/sys/kernel/unprivileged_userns_clone")))
    unshare = shutil.which("unshare")
    if unshare:
        code, output = _run([unshare, "--user", "--map-root-user", "--", "/bin/true"], timeout=8)
        result.append(Check("OK" if code == 0 else "WARN", "User namespaces",
                            "проба прошла" if code == 0 else (output or "проба не прошла") +
                            "; причина может быть в политике ядра, контейнере или поддержке unshare"))
    else:
        result.append(Check("WARN", "User namespaces", "unshare не найден: практическая проверка недоступна"))
    bwrap = shutil.which("bwrap", path=env.get("PATH"))
    if not bwrap and prefix:
        for path in (prefix / "libexec" / "flatpak-bwrap", prefix / "usr/libexec/flatpak-bwrap"):
            if path.is_file() and os.access(str(path), os.X_OK):
                bwrap = str(path)
                break
    if bwrap:
        code, output = _run([bwrap, "--ro-bind", "/", "/", "--proc", "/proc", "--dev", "/dev", "--", "/bin/true"], env, timeout=10)
        result.append(Check("OK" if code == 0 else "FAIL", "Bubblewrap",
                            f"{bwrap}: " + ("тест изоляции прошёл" if code == 0 else (output or "тест не прошёл"))))
    else:
        result.append(Check("WARN", "Bubblewrap", "исполняемый bwrap не найден; встроенный helper Flatpak может находиться в другом месте"))
    proxy = shutil.which("xdg-dbus-proxy", path=env.get("PATH"))
    result.append(Check("OK" if proxy else "WARN", "D-Bus proxy", proxy or "не найден в PATH; у сборки может быть встроенный helper"))
    result.append(Check("OK" if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") else "WARN",
                        "Графическая сессия", "доступна по переменным окружения" if os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") else "нет DISPLAY/WAYLAND_DISPLAY; OBS может не открыть окно"))
    return result


def _prepare(layout: Layout) -> None:
    for path in ("home", "config", "cache", "data", "installation"):
        (workspace(layout) / path).mkdir(parents=True, exist_ok=True)


def inspect_rpm(path: Path) -> List[Check]:
    """Только чтение RPM: метаданные, зависимости и проверка установленным rpm."""
    if not sys.platform.startswith("linux"):
        return [Check("FAIL", "RPM", "проверка RPM доступна только на Linux")]
    rpm = shutil.which("rpm")
    if not rpm:
        return [Check("FAIL", "RPM", "команда rpm не найдена")]
    path = Path(path).expanduser().resolve()
    if not path.is_file() or path.suffix.lower() != ".rpm":
        return [Check("FAIL", "RPM", f"файл не найден или не является RPM: {path}")]
    result = []
    for title, args in (("RPM метаданные", ["-qp", "--queryformat", "%{NAME} %{VERSION}-%{RELEASE} %{ARCH}\\n", str(path)]),
                        ("RPM зависимости", ["-qp", "--requires", str(path)]),
                        ("RPM подпись", ["-K", str(path)])):
        code, output = _run([rpm] + args, timeout=30)
        # rpm -K может успешно проверить только хеш, без доверенной подписи.
        status = ("INFO" if title == "RPM подпись" else "OK") if code == 0 else "WARN"
        result.append(Check(status, title, output or f"код {code}"))
    result.append(Check("INFO", "Проверка RPM", "Проверяйте вывод подписи и доверенный ключ РЕД ОС; метаданные не доказывают, что распакованная сборка запустится"))
    return result


def _run_logged(cmd, env, timeout, log):
    process = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    def consume():
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        with process.stdout as stream:
            while True:
                data = stream.read1(4096)
                if not data:
                    break
                message = decoder.decode(data).strip()
                if message:
                    log(message)
        rest = decoder.decode(b"", final=True).strip()
        if rest:
            log(rest)
    reader = threading.Thread(target=consume, daemon=True)
    reader.start()
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        raise
    finally:
        reader.join(timeout=3)


def app(layout: Layout, app_id: str, action: str, prefix: Optional[Path] = None, log=print, capture=False,
        telegram_proxy_port: Optional[int] = None) -> int:
    from .flathub_catalog import valid_id
    if not valid_id(app_id):
        raise LauncherError("Некорректный идентификатор приложения Flathub")
    if not sys.platform.startswith("linux"):
        raise LauncherError("экспериментальный Flatpak доступен только на Linux")
    binary = find_binary(prefix)
    if not binary:
        reasons = "\n".join(f"[{c.status}] {c.title}: {c.detail}" for c in diagnose(layout, prefix)
                            if c.status in ("FAIL", "WARN"))
        raise LauncherError("Flatpak не найден. Укажите --prefix для своей сборки.\n" + reasons)
    env = environment(layout, prefix)
    _prepare(layout)
    commands = {
        "install": [[binary, "remote-add", "--user", "--if-not-exists", "flathub", FLATHUB],
                    [binary, "install", "--user", "--app", "--noninteractive", "flathub", app_id]],
        "run": [[binary, "run", "--user", app_id]],
    }
    if telegram_proxy_port is not None:
        if app_id != TELEGRAM_ID or action != "run" or not isinstance(telegram_proxy_port, int) or not 1 <= telegram_proxy_port <= 65535:
            raise LauncherError("Некорректный порт прокси Telegram")
        commands["run"][0].extend(["--", f"tg://socks?server=127.0.0.1&port={telegram_proxy_port}"])
    if action not in commands:
        raise LauncherError("неизвестное действие Flatpak")
    for cmd in commands[action]:
        log("Эксперимент: " + " ".join(cmd))
        try:
            if capture:
                returncode = _run_logged(cmd, env, 3600 if action == "install" else None, log)
            else:
                proc = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, timeout=3600 if action == "install" else None)
                returncode = proc.returncode
        except (OSError, subprocess.TimeoutExpired) as e:
            raise LauncherError(f"Flatpak не запустился: {e}. Выполните flatpak-exp check") from None
        if returncode:
            reasons = "\n".join(f"[{c.status}] {c.title}: {c.detail}" for c in diagnose(layout, prefix)
                                if c.status in ("FAIL", "WARN"))
            raise LauncherError(f"Flatpak завершился с кодом {returncode}; вывод команды выше.\n" + reasons)
    return 0


def obs(layout: Layout, action: str, prefix: Optional[Path] = None, log=print, capture=False) -> int:
    return app(layout, OBS_ID, action, prefix, log, capture)
