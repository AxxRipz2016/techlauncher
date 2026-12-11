"""Клиент личного сервера сохранений: пароль и токен только в памяти."""

from __future__ import annotations

import hashlib
import base64
import http.client
import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from . import LauncherError, backups

MAX_ARCHIVE = 5 * 1024**3


class Client:
    def __init__(self, base: str):
        parts = urlsplit(base.strip())
        try:
            port = parts.port
        except ValueError:
            raise LauncherError("Некорректный порт сервера") from None
        if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password
                or parts.query or parts.fragment or ".." in parts.path.split("/")):
            raise LauncherError("Некорректный адрес сервера")
        if parts.scheme == "http" and parts.hostname not in ("localhost", "127.0.0.1", "::1"):
            raise LauncherError("Для удалённого сервера нужен HTTPS; HTTP разрешён только на этом компьютере")
        self.scheme, self.host, self.port = parts.scheme, parts.hostname, port
        self.base_path = parts.path.rstrip("/")
        self.token = None

    def _connection(self):
        cls = http.client.HTTPSConnection if self.scheme == "https" else http.client.HTTPConnection
        return cls(self.host, self.port, timeout=120)

    def _response(self, response):
        try:
            data = json.loads(response.read(1024 * 1024).decode("utf-8"))
        except (ValueError, UnicodeError):
            raise LauncherError(f"Сервер вернул некорректный ответ (HTTP {response.status})") from None
        if response.status >= 400:
            raise LauncherError(f"Сервер: {data.get('error', 'ошибка')} (HTTP {response.status})")
        return data

    def login(self, username: str, password: str):
        conn = self._connection()
        try:
            body = json.dumps({"username": username, "password": password}).encode("utf-8")
            conn.request("POST", self.base_path + "/v1/login", body,
                         {"Content-Type": "application/json", "Content-Length": str(len(body))})
            data = self._response(conn.getresponse())
            token = data.get("token")
            if not isinstance(token, str) or not token:
                raise LauncherError("Сервер не выдал токен входа")
            self.token = token
        except (OSError, http.client.HTTPException) as e:
            raise LauncherError(f"Нет связи с личным сервером: {e}") from None
        finally:
            conn.close()

    def _headers(self):
        if not self.token:
            raise LauncherError("Сначала войдите на личный сервер")
        return {"Authorization": "Bearer " + self.token}

    def logout(self):
        headers = self._headers()
        conn = self._connection()
        try:
            conn.request("POST", self.base_path + "/v1/logout", body=b"", headers=headers)
            self._response(conn.getresponse())
        except (OSError, http.client.HTTPException) as e:
            raise LauncherError(f"Не удалось отключить сессию сервера: {e}") from None
        finally:
            self.token = None
            conn.close()

    def list_videos(self):
        conn = self._connection()
        try:
            conn.request("GET", self.base_path + "/v1/videos", headers=self._headers())
            return self._response(conn.getresponse()).get("videos", [])
        except (OSError, http.client.HTTPException) as e:
            raise LauncherError(f"Не удалось получить список видео: {e}") from None
        finally:
            conn.close()

    def upload_video(self, path: Path):
        headers = self._headers()
        before = path.stat()
        if not 0 < before.st_size <= 20 * 1024**3:
            raise LauncherError("Размер видео должен быть от 1 байта до 20 ГБ")
        digest = hashlib.sha256()
        with path.open("rb") as src:
            for block in iter(lambda: src.read(1024 * 1024), b""):
                digest.update(block)
        after = path.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
            raise LauncherError("Запись ещё меняется: видео будет отправлено позже")
        headers.update({"Content-Length": str(before.st_size), "X-Content-SHA256": digest.hexdigest(),
                        "X-Video-Name": base64.b64encode(path.name.encode("utf-8")).decode("ascii")})
        conn = self._connection()
        try:
            conn.putrequest("PUT", self.base_path + "/v1/videos")
            for key, value in headers.items():
                conn.putheader(key, value)
            conn.endheaders()
            with path.open("rb") as src:
                remaining = before.st_size
                while remaining:
                    block = src.read(min(1024 * 1024, remaining))
                    if not block:
                        raise LauncherError("Файл видео изменился во время отправки")
                    conn.send(block)
                    remaining -= len(block)
            result = self._response(conn.getresponse())
            if result.get("sha256") != digest.hexdigest():
                raise LauncherError("Сервер не подтвердил контрольную сумму видео")
            return result
        except (OSError, http.client.HTTPException) as e:
            raise LauncherError(f"Не удалось отправить видео: {e}") from None
        finally:
            conn.close()

    def download_video(self, item: dict, destination: Path):
        import re
        video_id = item.get("id", "")
        if not re.fullmatch(r"[0-9a-f]{32}", video_id):
            raise LauncherError("Некорректный идентификатор видео")
        conn = self._connection()
        temp = None
        try:
            conn.request("GET", self.base_path + "/v1/videos/" + video_id, headers=self._headers())
            response = conn.getresponse()
            if response.status >= 400:
                self._response(response)
            if int(response.getheader("Content-Length") or 0) != item["size"]:
                raise LauncherError("Размер видео не совпадает")
            fd, name = tempfile.mkstemp(prefix=".techlauncher-video-", dir=str(destination.parent))
            temp = Path(name)
            digest = hashlib.sha256()
            remaining = item["size"]
            with os.fdopen(fd, "wb") as out:
                while remaining:
                    chunk = response.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise LauncherError("Загрузка видео прервалась")
                    out.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
            if digest.hexdigest() != item["sha256"]:
                raise LauncherError("Контрольная сумма видео не совпала")
            os.replace(str(temp), str(destination))
        except (OSError, ValueError, http.client.HTTPException) as e:
            raise LauncherError(f"Не удалось скачать видео: {e}") from None
        finally:
            if temp is not None and temp.exists():
                temp.unlink()
            conn.close()

    def upload(self, path: Path, mode: str = "full"):
        headers = self._headers()
        size = path.stat().st_size
        if not 0 < size <= MAX_ARCHIVE:
            raise LauncherError("Размер архива должен быть не более 5 ГБ")
        digest = hashlib.sha256()
        with path.open("rb") as src:
            for block in iter(lambda: src.read(1024 * 1024), b""):
                digest.update(block)
        headers.update({"Content-Type": "application/zip", "Content-Length": str(size), "X-Content-SHA256": digest.hexdigest()})
        conn = self._connection()
        try:
            conn.putrequest("PUT", self.base_path + _backup_path(mode))
            for key, value in headers.items():
                conn.putheader(key, value)
            conn.endheaders()
            with path.open("rb") as src:
                for block in iter(lambda: src.read(1024 * 1024), b""):
                    conn.send(block)
            result = self._response(conn.getresponse())
            if result.get("sha256") != digest.hexdigest():
                raise LauncherError("Сервер не подтвердил контрольную сумму")
        except (OSError, http.client.HTTPException) as e:
            raise LauncherError(f"Не удалось отправить сохранения: {e}") from None
        finally:
            conn.close()

    def download(self, path: Path, mode: str = "full"):
        headers = self._headers()
        conn = self._connection()
        try:
            conn.request("GET", self.base_path + _backup_path(mode), headers=headers)
            resp = conn.getresponse()
            if resp.status >= 400:
                self._response(resp)
            try:
                size = int(resp.getheader("Content-Length") or "0")
            except ValueError:
                raise LauncherError("Сервер прислал неверный размер архива") from None
            if not 0 < size <= MAX_ARCHIVE:
                raise LauncherError("Сервер прислал неверный размер архива")
            remaining = size
            with path.open("wb") as out:
                while remaining:
                    chunk = resp.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise LauncherError("Скачивание архива прервалось")
                    out.write(chunk)
                    remaining -= len(chunk)
        except (OSError, http.client.HTTPException) as e:
            raise LauncherError(f"Не удалось скачать сохранения: {e}") from None
        finally:
            conn.close()


def _backup_path(mode: str) -> str:
    if mode not in ("full", "quick"):
        raise LauncherError("Неизвестный тип копии")
    return "/v1/backup/quick" if mode == "quick" else "/v1/backup"


def save(client: Client, layout, mode: str = "full"):
    with tempfile.TemporaryDirectory(prefix="techlauncher-personal-") as d:
        archive = Path(d) / "backup.zip"
        backups.create_transfer(layout, archive, mode)
        client.upload(archive, mode)


def restore(client: Client, layout, mode: str = "full"):
    with tempfile.TemporaryDirectory(prefix="techlauncher-personal-") as d:
        archive = Path(d) / "backup.zip"
        client.download(archive, mode)
        return backups.restore_transfer(layout, archive)
