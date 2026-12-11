"""Личный сервер копий TechLauncher. Слушает только loopback; HTTPS снаружи — через прокси."""

from __future__ import annotations

import getpass
import base64
import hashlib
import hmac
import json
import os
import secrets
import re
import shutil
import tempfile
import threading
import time
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import LauncherError
from .backups import PORTABLE_MARKER

MAX_ARCHIVE = 5 * 1024**3
MAX_JSON = 4096
MAX_VIDEO = 20 * 1024**3
BACKUP_FILES = {"/v1/backup": ("backup.zip", "backup.previous.zip"),
                "/v1/backup/quick": ("backup.quick.zip", "backup.quick.previous.zip")}


def init_account(directory: Path, username: str, password: str) -> None:
    import re
    if not re.fullmatch(r"[A-Za-z0-9_]{3,32}", username):
        raise LauncherError("Логин: от 3 до 32 латинских букв, цифр или подчёркиваний")
    if len(password) < 12 or len(password) > 1024:
        raise LauncherError("Пароль должен содержать от 12 до 1024 символов")
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "account.json"
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1).hex()
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise LauncherError("Учётная запись уже существует; новая не создана") from None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump({"username": username, "salt": salt.hex(), "hash": digest}, out)
    except BaseException:
        path.unlink()
        raise


class PersonalServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, directory: Path, port: int = 0):
        self.directory = Path(directory).resolve()
        try:
            self.account = json.loads((self.directory / "account.json").read_text(encoding="utf-8"))
            bytes.fromhex(self.account["salt"])
            bytes.fromhex(self.account["hash"])
            self.account["username"]
        except (OSError, ValueError, KeyError, TypeError) as e:
            raise LauncherError(f"Не удалось прочитать личную учётную запись: {e}") from None
        self.sessions = {}
        self.guard = threading.RLock()
        self.transfer = threading.Lock()
        self.failures = 0
        self.lock_until = 0.0
        super().__init__(("127.0.0.1", port), Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = "TechLauncherPersonal/1"

    def setup(self):
        super().setup()
        self.connection.settimeout(120)

    def log_message(self, fmt, *args):
        pass  # Не сохранять токены и пароли в журнал HTTP.

    def _json(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self):
        header = self.headers.get("Authorization", "")
        token = header[7:] if header.startswith("Bearer ") else ""
        with self.server.guard:
            expires = self.server.sessions.get(token, 0)
            if expires <= time.time():
                self.server.sessions.pop(token, None)
                return False
        return True

    def do_POST(self):
        if self.path == "/v1/logout":
            if not self._authorized():
                return self._json(401, {"error": "Войдите заново"})
            token = self.headers.get("Authorization", "")[7:]
            with self.server.guard:
                self.server.sessions.pop(token, None)
            return self._json(200, {"ok": True})
        if self.path != "/v1/login":
            return self._json(404, {"error": "Не найдено"})
        with self.server.guard:
            if time.time() < self.server.lock_until:
                return self._json(429, {"error": "Слишком много попыток. Подождите пять минут"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if size < 1 or size > MAX_JSON:
                return self._json(400, {"error": "Некорректный запрос"})
            data = json.loads(self.rfile.read(size).decode("utf-8"))
            username, password = data["username"], data["password"]
            if not isinstance(username, str) or not isinstance(password, str) or len(password) > 1024:
                raise ValueError("bad credentials")
            account = self.server.account
            computed = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(account["salt"]), n=16384, r=8, p=1)
            valid = hmac.compare_digest(computed, bytes.fromhex(account["hash"])) and hmac.compare_digest(username.encode("utf-8"), account["username"].encode("utf-8"))
        except (ValueError, KeyError, UnicodeError, TypeError):
            valid = False
        with self.server.guard:
            if not valid:
                self.server.failures += 1
                if self.server.failures >= 5:
                    self.server.lock_until = time.time() + 300
                    self.server.failures = 0
                return self._json(401, {"error": "Неверный логин или пароль"})
            self.server.failures = 0
            token = secrets.token_urlsafe(32)
            now = time.time()
            self.server.sessions = {key: expiry for key, expiry in self.server.sessions.items() if expiry > now}
            self.server.sessions[token] = now + 3600
        return self._json(200, {"token": token, "expires_in": 3600})

    def do_PUT(self):
        if self.path == "/v1/videos":
            return self._put_video()
        if self.path not in BACKUP_FILES:
            return self._json(404, {"error": "Не найдено"})
        if not self._authorized():
            return self._json(401, {"error": "Войдите заново"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            expected = self.headers.get("X-Content-SHA256", "")
            if size <= 0 or size > MAX_ARCHIVE or len(expected) != 64:
                return self._json(400, {"error": "Некорректный размер или контрольная сумма"})
        except ValueError:
            return self._json(400, {"error": "Некорректный размер"})
        if not self.server.transfer.acquire(blocking=False):
            return self._json(409, {"error": "Другая передача уже выполняется"})
        temp = None
        try:
            fd, name = tempfile.mkstemp(prefix=".incoming-", suffix=".zip", dir=str(self.server.directory))
            temp = Path(name)
            digest = hashlib.sha256()
            remaining = size
            with os.fdopen(fd, "wb") as out:
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError("передача прервана")
                    out.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
            if not hmac.compare_digest(digest.hexdigest(), expected.lower()):
                raise ValueError("контрольная сумма не совпала")
            with zipfile.ZipFile(temp) as archive:
                if archive.getinfo(PORTABLE_MARKER).file_size > 16384:
                    raise ValueError("слишком большой манифест")
                metadata = json.loads(archive.read(PORTABLE_MARKER).decode("utf-8"))
                if metadata.get("format") != 1:
                    raise ValueError("неизвестный формат архива")
                expected_mode = "quick" if self.path.endswith("/quick") else "full"
                if metadata.get("mode", "full") != expected_mode:
                    raise ValueError("тип архива не соответствует выбранной копии")
            current_name, previous_name = BACKUP_FILES[self.path]
            current = self.server.directory / current_name
            previous = self.server.directory / previous_name
            if current.exists():
                os.replace(str(current), str(previous))
            try:
                os.replace(str(temp), str(current))
            except OSError:
                if previous.exists() and not current.exists():
                    os.replace(str(previous), str(current))
                raise
            self._json(200, {"ok": True, "size": size, "sha256": digest.hexdigest()})
        except (OSError, ValueError, KeyError, zipfile.BadZipFile, UnicodeError, TypeError):
            self._json(400, {"error": "Не удалось принять или проверить архив; предыдущая копия сохранена"})
        finally:
            if temp is not None and temp.exists():
                temp.unlink()
            self.server.transfer.release()

    def do_GET(self):
        if self.path == "/v1/videos" or self.path.startswith("/v1/videos/"):
            return self._get_video()
        if self.path not in BACKUP_FILES:
            return self._json(404, {"error": "Не найдено"})
        if not self._authorized():
            return self._json(401, {"error": "Войдите заново"})
        with self.server.transfer:
            path = self.server.directory / BACKUP_FILES[self.path][0]
            if not path.is_file():
                return self._json(404, {"error": "Сохранённой копии пока нет"})
            with path.open("rb") as src:
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(path.stat().st_size))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    self.wfile.write(chunk)

    def _put_video(self):
        if not self._authorized():
            return self._json(401, {"error": "Войдите заново"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            expected = self.headers.get("X-Content-SHA256", "")
            name = base64.b64decode(self.headers.get("X-Video-Name", ""), validate=True).decode("utf-8")
            if not 0 < size <= MAX_VIDEO or not re.fullmatch(r"[0-9a-f]{64}", expected):
                raise ValueError("размер или хеш")
            if not name or len(name) > 240 or any(c in name for c in "/\\\x00\r\n"):
                raise ValueError("имя")
        except (ValueError, UnicodeError):
            return self._json(400, {"error": "Некорректные данные видео"})
        directory = self.server.directory / "videos"
        directory.mkdir(parents=True, exist_ok=True)
        temp = None
        try:
            fd, filename = tempfile.mkstemp(prefix=".incoming-", dir=str(directory))
            temp = Path(filename)
            digest = hashlib.sha256()
            remaining = size
            with os.fdopen(fd, "wb") as out:
                while remaining:
                    chunk = self.rfile.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError("передача прервана")
                    out.write(chunk)
                    digest.update(chunk)
                    remaining -= len(chunk)
            if not hmac.compare_digest(digest.hexdigest(), expected):
                raise ValueError("контрольная сумма не совпала")
            video_id = secrets.token_hex(16)
            final = directory / (video_id + ".video")
            os.replace(str(temp), str(final))
            metadata = {"id": video_id, "name": name, "size": size, "sha256": expected, "created": time.time()}
            try:
                (directory / (video_id + ".json")).write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
            except OSError:
                final.unlink(missing_ok=True)
                raise
            self._json(200, metadata)
        except (OSError, ValueError):
            self._json(400, {"error": "Не удалось принять видео; проверьте соединение и место на диске"})
        finally:
            if temp is not None and temp.exists():
                temp.unlink()

    def _get_video(self):
        if not self._authorized():
            return self._json(401, {"error": "Войдите заново"})
        directory = self.server.directory / "videos"
        if self.path == "/v1/videos":
            items = []
            for path in directory.glob("*.json"):
                try:
                    item = json.loads(path.read_text(encoding="utf-8"))
                    if re.fullmatch(r"[0-9a-f]{32}", item.get("id", "")) and (directory / (item["id"] + ".video")).is_file():
                        items.append(item)
                except (OSError, ValueError, TypeError):
                    continue
            return self._json(200, {"videos": sorted(items, key=lambda x: x.get("created", 0), reverse=True)})
        video_id = self.path[len("/v1/videos/"):]
        if not re.fullmatch(r"[0-9a-f]{32}", video_id):
            return self._json(404, {"error": "Видео не найдено"})
        path = directory / (video_id + ".video")
        if not path.is_file():
            return self._json(404, {"error": "Видео не найдено"})
        with path.open("rb") as src:
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(path.stat().st_size))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            shutil.copyfileobj(src, self.wfile, 1024 * 1024)


def command(action: str, directory: Path, port: int = 3055) -> int:
    if action == "init":
        username = input("Личный логин (латиница): ").strip()
        password = getpass.getpass("Личный пароль (не менее 12 символов): ")
        if password != getpass.getpass("Повторите пароль: "):
            raise LauncherError("Пароли не совпадают")
        init_account(directory, username, password)
        print(f"Личная учётная запись создана в {directory}")
        return 0
    server = PersonalServer(directory, port)
    print(f"Личный сервер запущен на 127.0.0.1:{server.server_port}; внешний доступ требует HTTPS-прокси.", flush=True)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return 0
