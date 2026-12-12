"""Эксперимент: текстовый браузер на стандартной библиотеке Python.

Соблюдает обычные настройки сети и проверку TLS. JavaScript, изображения и
формы не поддерживаются; системные настройки и политики не меняются.
"""

import html.parser
import re
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from . import LauncherError

MAX_BYTES = 2 * 1024 * 1024
BLOCKS = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "section", "article", "tr", "header", "footer"}


def checked_url(value):
    value = value.strip()
    if "://" not in value:
        value = "https://" + value
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
            raise ValueError()
        _ = parts.port
    except ValueError:
        raise LauncherError("Введите корректный HTTP- или HTTPS-адрес без логина и пароля") from None
    return value


@dataclass
class Page:
    url: str
    status: int
    content_type: str
    content: str


def fetch(url):
    url = checked_url(url)
    req = Request(url, headers={"User-Agent": "TechLauncher-ExperimentalBrowser/1.0",
                                "Accept": "text/html,text/plain;q=0.9,*/*;q=0.1"})
    try:
        try:
            response = urlopen(req, timeout=20)
        except HTTPError as e:
            response = e
        with response:
            content_type = response.headers.get_content_type()
            if content_type not in ("text/html", "text/plain", "application/xhtml+xml"):
                raise LauncherError(f"Этот браузер не умеет отображать тип {content_type}")
            data = response.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise LauncherError("Страница больше 2 МБ; экспериментальный браузер не может её открыть")
            charset = response.headers.get_content_charset() or "utf-8"
            try:
                text = data.decode(charset, errors="replace")
            except LookupError:
                text = data.decode("utf-8", errors="replace")
            return Page(response.geturl(), response.status, content_type, text)
    except LauncherError:
        raise
    except (OSError, URLError, ValueError) as e:
        raise LauncherError(f"Не удалось открыть сайт: {e}") from None


class TextPage(html.parser.HTMLParser):
    def __init__(self, base):
        super().__init__(convert_charrefs=True)
        self.base = base
        self.parts = []
        self.hidden = 0
        self.href = None

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "head"):
            self.hidden += 1
        if self.hidden:
            return
        if tag in BLOCKS:
            self.parts.append(("\n", None))
        if tag == "a":
            value = dict(attrs).get("href", "")
            resolved = urljoin(self.base, value)
            self.href = resolved if urlsplit(resolved).scheme in ("http", "https") else None

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "head") and self.hidden:
            self.hidden -= 1
            return
        if self.hidden:
            return
        if tag == "a":
            self.href = None
        if tag in BLOCKS:
            self.parts.append(("\n", None))

    def handle_data(self, data):
        if not self.hidden:
            text = re.sub(r"\s+", " ", data)
            if text.strip():
                self.parts.append((text, self.href))


def render(page):
    if page.content_type == "text/plain":
        return [(page.content, None)]
    parser = TextPage(page.url)
    parser.feed(page.content)
    return parser.parts
