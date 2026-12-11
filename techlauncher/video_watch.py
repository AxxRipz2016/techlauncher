"""Отправка новых законченных записей OBS при работающем лаунчере (Linux)."""

import os
import json
import sys
import time
import threading
from pathlib import Path

VIDEO_SUFFIXES = {".mkv", ".mp4", ".mov", ".flv", ".ts"}
_TRANSFER_LOCK = threading.Lock()


def open_by_user(path: Path) -> bool:
    """Консервативная проверка дескрипторов процессов текущего пользователя."""
    if not sys.platform.startswith("linux") or not Path("/proc/self/fd").is_dir():
        return True
    target = path.stat()
    uid = os.getuid()
    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        try:
            if process.stat().st_uid != uid:
                continue
            descriptors = list((process / "fd").iterdir())
        except FileNotFoundError:
            continue
        except PermissionError:
            return True
        for descriptor in descriptors:
            try:
                info = descriptor.stat()
                if (info.st_dev, info.st_ino) == (target.st_dev, target.st_ino):
                    return True
            except FileNotFoundError:
                continue
            except PermissionError:
                return True
    return False


def watch(directory, client, stop, log, state_path, interval=10):
    directory = Path(directory)
    try:
        list(directory.iterdir())
    except OSError as e:
        log(f"Папка записей недоступна: {e}")
        return
    state_path = Path(state_path)
    log("Автоотправка включена: отслеживаются видео в " + str(directory))
    while not stop.wait(interval):
        try:
            with _TRANSFER_LOCK:
                try:
                    state = json.loads(state_path.read_text(encoding="utf-8"))
                except FileNotFoundError:
                    state = {}
                for path in directory.iterdir():
                    if stop.is_set():
                        return
                    if path.suffix.lower() not in VIDEO_SUFFIXES or not path.is_file():
                        continue
                    stat = path.stat()
                    key = str(path.resolve())
                    signature = [stat.st_size, stat.st_mtime_ns]
                    if state.get(key) == signature or not stat.st_size or time.time() - stat.st_mtime < 30 or open_by_user(path):
                        continue
                    log("Отправка видео: " + path.name)
                    client.upload_video(path)
                    state[key] = signature
                    state_path.parent.mkdir(parents=True, exist_ok=True)
                    temporary = state_path.with_suffix(".tmp")
                    temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
                    os.replace(str(temporary), str(state_path))
                    log("Видео сохранено на сервере: " + path.name)
        except Exception as e:
            log(f"Автоотправка видео: {e}. Повторная попытка через {interval} с.")
