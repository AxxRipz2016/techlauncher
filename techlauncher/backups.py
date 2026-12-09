"""Переносимые резервные копии сохранений и установка файлов модов Minecraft."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from . import LauncherError

MARKER = "techlauncher-backup.json"


def backup_saves(source: Path, destination: Path, game: str) -> None:
    if not source.is_dir():
        raise LauncherError(f"Папка сохранений ещё не создана: {source}")
    if source.resolve() in destination.resolve().parents:
        raise LauncherError("Выберите место для архива вне папки сохранений")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".techlauncher-", suffix=".zip", dir=str(destination.parent))
    os.close(fd)
    temp = Path(name)
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(MARKER, json.dumps({"format": 1, "game": game}))
            zf.writestr("saves/", "")
            for path in source.rglob("*"):
                if path.is_symlink():
                    raise LauncherError(f"Символическая ссылка в сохранениях: {path}")
                if path.is_file():
                    zf.write(path, "saves/" + path.relative_to(source).as_posix())
        os.replace(str(temp), str(destination))
    finally:
        if temp.exists():
            temp.unlink()


def restore_saves(backup: Path, destination: Path, game: str) -> Path | None:
    """Восстановить архив; прежнюю папку оставить рядом и вернуть её путь."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".techlauncher-restore-", dir=str(destination.parent)) as tmp:
        staging = Path(tmp) / "saves"
        staging.mkdir()
        try:
            with zipfile.ZipFile(backup) as zf:
                if "saves/" not in zf.namelist():
                    raise LauncherError("В архиве нет папки сохранений")
                meta = json.loads(zf.read(MARKER).decode("utf-8"))
                if meta != {"format": 1, "game": game}:
                    raise LauncherError("Архив не подходит для этой игры")
                for info in zf.infolist():
                    if info.filename == MARKER or info.filename == "saves/":
                        continue
                    if not info.filename.startswith("saves/"):
                        raise LauncherError("Неизвестный файл в архиве сохранений")
                    target = (staging / info.filename[len("saves/"):]).resolve()
                    if staging.resolve() not in target.parents or (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise LauncherError("Небезопасный путь в архиве сохранений")
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info) as src, target.open("wb") as out:
                            shutil.copyfileobj(src, out)
        except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
            raise LauncherError(f"Не удалось прочитать архив сохранений: {e}") from e
        previous = None
        if destination.exists():
            suffix = datetime.now().strftime("%Y%m%d-%H%M%S")
            previous = destination.with_name(destination.name + ".before-" + suffix)
            counter = 1
            while previous.exists():
                previous = destination.with_name(destination.name + ".before-" + suffix + f"-{counter}")
                counter += 1
            destination.rename(previous)
        try:
            staging.rename(destination)
        except OSError:
            if previous is not None:
                previous.rename(destination)
            raise
        return previous


def install_mod(source: Path, mods_dir: Path) -> Path:
    if source.suffix.lower() != ".jar" or not zipfile.is_zipfile(source):
        raise LauncherError("Выберите файл мода Minecraft в формате .jar")
    mods_dir.mkdir(parents=True, exist_ok=True)
    target = mods_dir / source.name
    try:
        with source.open("rb") as src, target.open("xb") as out:
            try:
                shutil.copyfileobj(src, out)
            except BaseException:
                out.close()
                target.unlink()
                raise
    except FileExistsError:
        raise LauncherError(f"Мод с таким именем уже существует: {target.name}") from None
    return target


# Only these data directories are portable. In particular accounts.json and Wine
# are not included: they contain credentials or machine-specific state.
PORTABLE_COMPONENTS = ("settings.json", "minecraft/game", "minecraft/versions", "scpcb/instances")
QUICK_COMPONENTS = ("settings.json", "minecraft/game/saves", "minecraft/game/options.txt",
                    "minecraft/game/optionsof.txt", "minecraft/game/servers.dat", "minecraft/game/config")
PORTABLE_MARKER = "techlauncher-transfer.json"


def _quick_component(name: str) -> bool:
    parts = PurePosixPath(name).parts
    if PurePosixPath(name).as_posix() != name:
        return False
    if name in QUICK_COMPONENTS:
        return True
    return (len(parts) >= 4 and parts[:2] == ("scpcb", "instances")
            and all(part not in ("", ".", "..") and "\\" not in part and ":" not in part for part in parts)
            and parts[-1] in ("Saves", "options.ini"))


def _quick_sources(layout):
    from . import scpcb
    root = layout.main_dir.resolve()
    result = list(QUICK_COMPONENTS)
    for inst in scpcb.list_instances(layout):
        parent = inst.exe_path.parent.resolve()
        instance_dir = inst.dir.resolve()
        if parent != instance_dir and instance_dir not in parent.parents:
            raise LauncherError(f"Путь игры выходит за пределы копии SCP:CB: {inst.name}")
        for item in (parent / "Saves", parent / "options.ini"):
            try:
                name = item.relative_to(root).as_posix()
            except ValueError:
                raise LauncherError(f"Некорректный путь копии SCP:CB: {inst.name}") from None
            if not _quick_component(name):
                raise LauncherError(f"Некорректное имя копии SCP:CB: {inst.name}")
            result.append(name)
    return result


def create_transfer(layout, destination: Path, mode: str = "full") -> None:
    """Собрать пользовательские данные для переноса между компьютерами."""
    root = layout.main_dir.resolve()
    destination = Path(destination)
    included = []
    if mode not in ("full", "quick"):
        raise LauncherError("Неизвестный тип копии")
    choices = PORTABLE_COMPONENTS if mode == "full" else _quick_sources(layout)
    for name in choices:
        path = root.joinpath(*name.split("/"))
        if path.is_symlink():
            raise LauncherError(f"Символическая ссылка в данных: {path}")
        if path.exists():
            included.append(name)
            if path.resolve() == destination.resolve():
                raise LauncherError("Нельзя заменить архивом файл данных лаунчера")
            if path.is_dir() and path.resolve() in destination.resolve().parents:
                raise LauncherError("Выберите место вне переносимых папок")
    if not included:
        raise LauncherError("Нет данных лаунчера для сохранения")
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".techlauncher-transfer-", suffix=".zip", dir=str(destination.parent))
    os.close(fd)
    temp = Path(temporary)
    try:
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            zf.writestr(PORTABLE_MARKER, json.dumps({"format": 1, "mode": mode, "components": included}))
            for name in included:
                source = root.joinpath(*name.split("/"))
                if source.is_file():
                    zf.write(source, "data/" + name)
                    continue
                zf.writestr("data/" + name + "/", "")
                for item in source.rglob("*"):
                    if item.is_symlink():
                        raise LauncherError(f"Символическая ссылка в данных: {item}")
                    if item.is_file():
                        zf.write(item, "data/" + item.relative_to(root).as_posix())
        os.replace(str(temp), str(destination))
    finally:
        if temp.exists():
            temp.unlink()


def restore_transfer(layout, source: Path):
    """Восстановить данные с откатом при ошибке; прежние папки сохранить рядом."""
    root = layout.main_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".techlauncher-transfer-", dir=str(root)) as temporary:
        staging = Path(temporary)
        try:
            with zipfile.ZipFile(source) as zf:
                meta = json.loads(zf.read(PORTABLE_MARKER).decode("utf-8"))
                components = meta.get("components")
                mode = meta.get("mode", "full")
                if meta.get("format") != 1 or not isinstance(components, list) or not components:
                    raise LauncherError("Неизвестный формат архива")
                if mode not in ("full", "quick") or not all(isinstance(c, str) for c in components):
                    raise LauncherError("Некорректный тип копии")
                if len(set(components)) != len(components) or any(
                        c not in PORTABLE_COMPONENTS if mode == "full" else not _quick_component(c) for c in components):
                    raise LauncherError("Некорректный список данных в архиве")
                if any(a != b and b.startswith(a + "/") for a in components for b in components):
                    raise LauncherError("Пересекающиеся папки в архиве")
                seen = set()
                for info in zf.infolist():
                    if info.filename == PORTABLE_MARKER:
                        continue
                    name = info.filename
                    parts = PurePosixPath(name).parts
                    if "\\" in name or not parts or parts[0] != "data" or ".." in parts:
                        raise LauncherError("Небезопасный путь в архиве")
                    relative = "/".join(parts[1:])
                    if not any(relative == c or relative.startswith(c + "/") for c in components):
                        raise LauncherError("Неизвестные данные в архиве")
                    if (info.external_attr >> 16) & 0o170000 == 0o120000 or name in seen:
                        raise LauncherError("Ссылка или повторяющийся файл в архиве")
                    seen.add(name)
                    target = (staging / relative).resolve()
                    if staging.resolve() not in target.parents:
                        raise LauncherError("Небезопасный путь в архиве")
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with zf.open(info) as inp, target.open("wb") as out:
                            shutil.copyfileobj(inp, out, 1024 * 1024)
                if any(not staging.joinpath(*c.split("/")).exists() for c in components):
                    raise LauncherError("В архиве отсутствуют заявленные данные")
                for component in components:
                    staged = staging.joinpath(*component.split("/"))
                    is_file = component.endswith((".json", ".txt", ".dat", ".ini"))
                    if (is_file and not staged.is_file()) or (not is_file and not staged.is_dir()):
                        raise LauncherError("Неверный тип файла или папки в архиве")
        except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as e:
            raise LauncherError(f"Не удалось прочитать архив: {e}") from e
        moved = []
        suffix = datetime.now().strftime("%Y%m%d-%H%M%S")
        if mode == "quick":
            for component in components:
                parts = PurePosixPath(component).parts
                if parts[:2] == ("scpcb", "instances"):
                    base = root.joinpath(*parts[:3])
                    if not (base / "techlauncher-instance.json").is_file() or not root.joinpath(*parts[:-1]).is_dir():
                        raise LauncherError(f"Сначала установите копию SCP:CB с именем {parts[2]} в том же расположении")
        try:
            for component in components:
                target = root.joinpath(*component.split("/"))
                resolved_parent = target.parent.resolve()
                if resolved_parent != root and root not in resolved_parent.parents:
                    raise LauncherError("Папка назначения ведёт за пределы лаунчера")
                target.parent.mkdir(parents=True, exist_ok=True)
                if root not in target.resolve().parents:
                    raise LauncherError("Папка назначения ведёт за пределы лаунчера")
                previous = None
                if target.exists():
                    previous = target.with_name(target.name + ".before-" + suffix)
                    number = 1
                    while previous.exists():
                        previous = target.with_name(target.name + ".before-" + suffix + f"-{number}")
                        number += 1
                    target.rename(previous)
                moved.append((target, previous, False))
                staging.joinpath(*component.split("/")).rename(target)
                moved[-1] = (target, previous, True)
        except Exception:
            for target, previous, installed in reversed(moved):
                if installed:
                    if target.is_dir():
                        shutil.rmtree(target)
                    else:
                        target.unlink()
                if previous is not None:
                    previous.rename(target)
            raise
        return [old for _, old, _ in moved if old is not None]
