"""Каталог модов Modrinth и установка совместимых файлов."""

from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path
from urllib.parse import urlencode

from .. import LauncherError, backups, net

API = "https://api.modrinth.com/v2"
LOADERS = ("fabric", "forge", "neoforge", "quilt")


def _query(path: str, params: dict):
    return net.get_json(API + path + "?" + urlencode(params))


def search(query: str, version: str, loader: str):
    if loader not in LOADERS or not version:
        raise LauncherError("Выберите версию Minecraft и загрузчик модов")
    facets = [["project_type:mod"], ["versions:" + version], ["categories:" + loader]]
    return _query("/search", {"query": query, "facets": json.dumps(facets), "limit": 30})["hits"]


def _id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9]{8}", value or ""):
        raise LauncherError("Некорректный идентификатор мода")
    return value


def plan(project_id: str, version: str, loader: str):
    """Найти версии выбранного мода и его обязательных зависимостей."""
    if loader not in LOADERS or not version:
        raise LauncherError("Выберите версию Minecraft и загрузчик модов")
    selected, seen = [], set()

    def visit(project, exact=None):
        if exact:
            data = net.get_json(API + "/version/" + _id(exact))
            if project and data.get("project_id") != project:
                raise LauncherError("Зависимость указывает на другую версию мода")
            if version not in data.get("game_versions", []) or loader not in data.get("loaders", []):
                raise LauncherError("Обязательная зависимость несовместима с выбранной версией")
        else:
            versions = _query("/project/" + _id(project) + "/version", {
                "game_versions": json.dumps([version]), "loaders": json.dumps([loader])})
            if not versions:
                raise LauncherError("Совместимая версия мода или его зависимости не найдена")
            data = versions[0]
        vid = _id(data.get("id"))
        if vid in seen:
            return
        seen.add(vid)
        for dep in data.get("dependencies", []):
            if dep.get("dependency_type") == "required":
                if not dep.get("project_id") and not dep.get("version_id"):
                    raise LauncherError("Зависимость мода нужно установить вручную")
                visit(dep.get("project_id"), dep.get("version_id"))
        files = data.get("files", [])
        primary = next((f for f in files if f.get("primary")), files[0] if files else None)
        if not primary:
            raise LauncherError("У версии мода нет файла для загрузки")
        filename, url = primary.get("filename", ""), primary.get("url", "")
        sha1 = primary.get("hashes", {}).get("sha1", "")
        if (not filename or Path(filename).name != filename or "\\" in filename or
                not filename.lower().endswith(".jar") or not url.startswith("https://") or
                not re.fullmatch(r"[0-9a-fA-F]{40}", sha1)):
            raise LauncherError("Некорректные данные файла мода от Modrinth")
        selected.append(primary)

    visit(_id(project_id))
    return selected


def install(files, mods_dir: Path):
    mods_dir.mkdir(parents=True, exist_ok=True)
    installed = []
    with tempfile.TemporaryDirectory(prefix="techlauncher-mods-") as temp:
        downloaded = []
        for item in files:
            name, sha1 = item["filename"], item["hashes"]["sha1"]
            dest = mods_dir / name
            if dest.exists():
                if net.file_ok(dest, item.get("size"), sha1, deep=True):
                    continue
                raise LauncherError(f"Файл {name} уже существует и отличается; установка остановлена")
            tmp = Path(temp) / name
            net.download_file(net.Download(item["url"], tmp, item.get("size"), sha1=sha1))
            downloaded.append(tmp)
        try:
            for path in downloaded:
                installed.append(backups.install_mod(path, mods_dir))
        except Exception:
            for path in installed:
                path.unlink()
            raise
    return installed
