"""Чтение открытого каталога модов SCP:CB на ModDB."""

from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
import re
import hashlib
import os
import tempfile
import zipfile
from pathlib import Path

from . import LauncherError

URL = "https://www.moddb.com/games/scp-containment-breach/mods"
USER_AGENT = "Mozilla/5.0 (compatible; TechLauncher/0.1; +https://github.com/AxxRipz2016/techlauncher)"


class _Parser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.items, self.current = [], None
        self.depth, self.tag = 0, None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()
        if self.current is None and tag == "div" and "rowcontent" in classes:
            self.current = {"title": "", "description": "", "author": "Автор указан на ModDB", "icon_url": "", "url": ""}
            self.depth = 1
            return
        if self.current is None:
            return
        if tag == "div":
            self.depth += 1
        if tag == "a" and attrs.get("href", "").startswith("/mods/") and "image" in classes:
            self.current["url"] = urljoin("https://www.moddb.com", attrs["href"])
        if tag == "img" and not self.current["icon_url"]:
            self.current["icon_url"] = attrs.get("data-src", attrs.get("src", ""))
        if tag in ("h4", "p"):
            self.tag = tag

    def handle_data(self, data):
        if self.current and self.tag:
            key = "title" if self.tag == "h4" else "description"
            self.current[key] += data

    def handle_endtag(self, tag):
        if self.current is None:
            return
        if tag == self.tag:
            self.tag = None
        if tag == "div":
            self.depth -= 1
            if self.depth == 0:
                if self.current["url"] and self.current["title"].strip():
                    self.current["title"] = self.current["title"].strip()
                    self.current["description"] = self.current["description"].strip()
                    self.items.append(self.current)
                self.current = None


def _read(url):
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "www.moddb.com":
        raise LauncherError("Некорректная ссылка ModDB")
    try:
        req = Request(url, headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=20) as response:
            if urlparse(response.geturl()).hostname != "www.moddb.com":
                raise LauncherError("ModDB перенаправил на неизвестный сайт")
            return response.read(2 * 1024 * 1024).decode("utf-8", "replace")
    except OSError as e:
        raise LauncherError(f"Не удалось загрузить каталог ModDB: {e}") from e


def browse():
    parser = _Parser()
    parser.feed(_read(URL))
    if not parser.items:
        raise LauncherError("ModDB не вернул список модов")
    return parser.items


def files(mod_url):
    parsed = urlparse(mod_url)
    if parsed.scheme != "https" or parsed.hostname != "www.moddb.com" or not re.fullmatch(r"/mods/[a-zA-Z0-9-]+/?", parsed.path):
        raise LauncherError("Некорректная страница мода ModDB")
    parser = _Parser()
    parser.feed(_read(mod_url.rstrip("/") + "/downloads"))
    prefix = parsed.path.rstrip("/") + "/downloads/"
    return [item for item in parser.items if urlparse(item["url"]).path.startswith(prefix)]


def mirror(file_url):
    parsed = urlparse(file_url)
    if parsed.hostname != "www.moddb.com" or parsed.scheme != "https" or not re.fullmatch(r"/mods/[a-zA-Z0-9-]+/downloads/[a-zA-Z0-9-]+/?", parsed.path):
        raise LauncherError("Некорректная страница файла ModDB")
    page = _read(file_url)
    match = re.search(r'href=["\'](/downloads/start/\d+)["\']', page)
    if not match:
        raise LauncherError("У файла нет доступной ссылки загрузки")
    start = _read(urljoin("https://www.moddb.com", match.group(1)))
    match = re.search(r'href=["\'](/downloads/mirror/\d+/\d+/[a-zA-Z0-9]+)["\']', start)
    if not match:
        raise LauncherError("ModDB не предоставил зеркало загрузки")
    return urljoin("https://www.moddb.com", match.group(1))


def install(file_url, layout, progress=None, log=print):
    """Скачать ZIP через зеркало ModDB и импортировать отдельную копию SCP."""
    from . import scpcb
    name = "moddb-" + hashlib.sha256(file_url.encode("utf-8")).hexdigest()[:12]
    if (layout.scp_instances / name).exists():
        raise LauncherError("Этот файл уже установлен как отдельная копия SCP:CB")
    url = mirror(file_url)
    layout.cache_dir.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="moddb-", suffix=".zip", dir=str(layout.cache_dir))
    os.close(fd)
    path = Path(tmp_name)
    try:
        req = Request(url, headers={"User-Agent": USER_AGENT, "Referer": file_url})
        try:
            with urlopen(req, timeout=60) as response:
                final = urlparse(response.geturl())
                host = (final.hostname or "").lower()
                if final.scheme != "https" or not (host.endswith(".dl.dbolical.com") or host.endswith(".moddb.com")):
                    raise LauncherError("ModDB перенаправил загрузку на неизвестный сервер")
                total = int(response.headers.get("Content-Length") or 0)
                if total > 2 * 1024**3:
                    raise LauncherError("Архив слишком большой (более 2 ГБ)")
                done = 0
                with path.open("wb") as out:
                    while True:
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        done += len(chunk)
                        if done > 2 * 1024**3:
                            raise LauncherError("Архив слишком большой (более 2 ГБ)")
                        out.write(chunk)
                        if progress:
                            progress(done, total, 0, 1)
                if total and done != total:
                    raise LauncherError("Загрузка архива прервалась")
        except (OSError, ValueError) as e:
            raise LauncherError(f"Ошибка загрузки ModDB: {e}") from e
        if not zipfile.is_zipfile(path):
            raise LauncherError("Этот файл не ZIP-архив. Скачайте его с ModDB и установите вручную")
        with zipfile.ZipFile(path) as zf:
            if not any(i.filename.lower().endswith(".exe") and not i.is_dir() for i in zf.infolist()):
                raise LauncherError("В архиве нет игры: возможно, это патч. Такой мод нужно устанавливать вручную")
        return scpcb.import_path(layout, path, name, label=file_url, log=log)
    finally:
        if path.exists():
            path.unlink()
