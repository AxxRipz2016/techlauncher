"""Подготовка версии и запуск Minecraft."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading

from portablemc import standard as pmc
from portablemc.auth import AuthSession
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from .. import LauncherError, __version__, net
from ..paths import Layout
from . import install, java, rules, versions
from .auth import Account

# Аргументы старых версий, у которых в JSON есть только "minecraftArguments".
LEGACY_JVM_ARGS = ["-Djava.library.path=${natives_directory}", "-cp", "${classpath}"]

# progress(этап, скачано_байт, всего_байт, скачано_файлов, всего_файлов)
StageProgress = Optional[Callable[[str, int, int, int, int], None]]


@dataclass
class Options:
    memory_mb: int = 2048
    resolution: Optional[Tuple[int, int]] = None
    java_path: Optional[str] = None
    demo: bool = False
    server: Optional[str] = None          # "host" или "host:port"
    extra_jvm: List[str] = field(default_factory=list)


@dataclass
class Prepared:
    version_id: str
    installer: object
    environment: object


def _features(opts: Options) -> Dict[str, bool]:
    return {
        "is_demo_user": opts.demo,
        "has_custom_resolution": opts.resolution is not None,
        "has_quick_play_support": False,
        "is_quick_play_singleplayer": False,
        "is_quick_play_multiplayer": False,
        "is_quick_play_realms": False,
    }


def prepare(layout: Layout, version: str, opts: Options, progress: StageProgress = None,
            log: Callable[[str], None] = print) -> Prepared:
    context = pmc.Context(main_dir=layout.mc_dir, work_dir=layout.mc_game)
    installer = pmc.Version(version or "release", context=context)
    installer.fixes[pmc.Version.FIX_LEGACY_PROXY] = False
    installer.demo = opts.demo
    installer.resolution = opts.resolution
    if opts.java_path:
        installer.jvm_path = Path(opts.java_path)
        if not installer.jvm_path.is_file():
            raise LauncherError(f"Java not found: {opts.java_path}")
    if opts.server:
        host, sep, port = opts.server.partition(":")
        try:
            installer.set_quick_play_multiplayer(host, int(port) if sep else 25565)
        except ValueError:
            raise LauncherError("Invalid server port") from None
    log(f"PortableMC: Minecraft {version}...")
    class ProgressWatcher(pmc.Watcher):
        def handle(self, event):
            if not progress:
                return
            if isinstance(event, pmc.DownloadStartEvent):
                self.total = event.entries_count
                progress("PortableMC", 0, 0, 0, self.total)
            elif isinstance(event, pmc.DownloadProgressEvent):
                progress("PortableMC", 0, 0, event.count, getattr(self, "total", 0))
    try:
        environment = installer.install(watcher=ProgressWatcher())
    except Exception as e:
        raise LauncherError(f"PortableMC: {e}") from e
    return Prepared(installer.version, installer, environment)


def _expand(items: list, features: Dict[str, bool]) -> List[str]:
    out: List[str] = []
    for item in items:
        if isinstance(item, str):
            out.append(item)
        elif rules.allowed(item.get("rules"), features):
            value = item.get("value")
            out.extend(value if isinstance(value, list) else [value])
    return out


_PLACEHOLDER = re.compile(r"\$\{([A-Za-z0-9_]+)\}")


def _substitute(args: List[str], values: Dict[str, str]) -> List[str]:
    return [_PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), a) for a in args]


class _Session(AuthSession):
    def __init__(self, account):
        super().__init__()
        self.username, self.uuid = account.username, account.uuid
        self.access_token = account.access_token
        self.user_type = account.user_type
        self.xuid = account.xuid or "0"

    def get_xuid(self):
        return self.xuid


def _environment(prep: Prepared, account: Account, opts: Options):
    prep.installer.auth_session = _Session(account)
    env = prep.installer._resolve_env(pmc.Watcher())
    env.jvm_args[1:1] = [f"-Xmx{opts.memory_mb}M", f"-Xms{min(opts.memory_mb, 512)}M"] + opts.extra_jvm
    return env


def command(layout: Layout, prep: Prepared, account: Account, opts: Options) -> List[str]:
    env = _environment(prep, account, opts)
    replacements = dict(env.args_replacements, natives_directory="<PortableMC-natives>")
    return (list(pmc.replace_list_vars(env.jvm_args, replacements)) + [env.main_class]
            + list(pmc.replace_list_vars(env.game_args, replacements)))


def start(layout: Layout, prep: Prepared, account: Account, opts: Options,
          popen_kwargs: Optional[dict] = None) -> subprocess.Popen:
    env = _environment(prep, account, opts)
    layout.mc_game.mkdir(parents=True, exist_ok=True)
    ready = threading.Event()
    result = {}

    class LauncherRunner(pmc.StandardRunner):
        def process_create(self, args, work_dir):
            process = subprocess.Popen(args, cwd=str(work_dir), **(popen_kwargs or {}))
            result["process"] = process
            ready.set()
            return process

    def run():
        try:
            LauncherRunner().run(env)
        except Exception as e:
            result["error"] = e
        finally:
            ready.set()

    threading.Thread(target=run, daemon=True, name="PortableMC runner").start()
    ready.wait()
    if "error" in result:
        raise LauncherError(f"PortableMC launch: {result['error']}")
    return result["process"]


class LogFormatter:
    """Переводит XML-лог игры (формат log4j от Mojang) в обычные строки.

    Пример входа:
        <log4j:Event logger="..." timestamp="1794663325544" level="INFO" thread="Render thread">
          <log4j:Message><![CDATA[Setting user: Danik]]></log4j:Message>
        </log4j:Event>
    Выход: "[12:34:56] [Render thread/INFO] Setting user: Danik"
    Строки не в формате XML передаются как есть.
    """

    _EVENT = re.compile(r'<log4j:Event\b[^>]*?timestamp="(\d+)"[^>]*?level="(\w+)"[^>]*?thread="([^"]*)"')

    def __init__(self) -> None:
        self.header: Optional[str] = None
        self.text: List[str] = []
        self.in_cdata = False

    def feed(self, line: str) -> List[str]:
        line = line.rstrip("\r\n")
        if self.header is None:
            m = self._EVENT.search(line)
            if not m:
                return [line] if line.strip() else []
            import time as _time
            stamp = _time.strftime("%H:%M:%S", _time.localtime(int(m.group(1)) / 1000))
            self.header = f"[{stamp}] [{m.group(3)}/{m.group(2)}]"
            self.text = []
            return []
        if "</log4j:Event>" in line:
            out = [f"{self.header} {self.text[0] if self.text else ''}"] + self.text[1:]
            self.header = None
            return out
        if self.in_cdata or "<![CDATA[" in line:
            part = line.split("<![CDATA[", 1)[1] if "<![CDATA[" in line else line
            if "]]>" in part:
                part = part.split("]]>", 1)[0]
                self.in_cdata = False
            else:
                self.in_cdata = True
            self.text.append(part)
        return []


def mask_command(cmd: List[str], account: Account) -> List[str]:
    """Команда для показа на экране: без токена доступа."""
    secret = account.access_token
    if not secret or secret == "0":
        return cmd
    return [c.replace(secret, "***") for c in cmd]
