"""Поиск приложений в публичном каталоге Flathub."""

import json
import re
from urllib.request import Request, urlopen

from . import LauncherError

API = "https://flathub.org/api/v2/"
APP_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_][A-Za-z0-9_-]*){2,}\Z")


def valid_id(value):
    return isinstance(value, str) and len(value) <= 255 and bool(APP_ID.fullmatch(value))


def search(query="", page=1):
    if not isinstance(query, str) or len(query) > 200 or not isinstance(page, int) or page < 1:
        raise LauncherError("Некорректный запрос к Flathub")
    data = json.dumps({"query": query.strip(), "filters": [], "page": page}).encode("utf-8")
    request = Request(API + "search", data=data, headers={"Content-Type": "application/json", "User-Agent": "TechLauncher/1"})
    try:
        with urlopen(request, timeout=20) as response:
            data = response.read(4 * 1024 * 1024 + 1)
        if len(data) > 4 * 1024 * 1024:
            raise ValueError("слишком большой ответ")
        result = json.loads(data.decode("utf-8"))
        hits = result["hits"]
        if not isinstance(hits, list):
            raise ValueError("неверный список")
        return {"items": [{"id": row["app_id"], "title": str(row.get("name") or row["app_id"]),
                            "author": str(row.get("developer_name") or "Автор не указан"),
                            "summary": str(row.get("summary") or ""),
                            "description": str(row.get("description") or ""),
                            "verified": bool(row.get("verification_verified")),
                            "icon_url": str(row.get("icon") or "")}
                           for row in hits if isinstance(row, dict) and valid_id(row.get("app_id"))],
                "page": int(result.get("page", page)), "pages": int(result.get("totalPages", 1))}
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise LauncherError(f"Не удалось загрузить каталог Flathub: {e}") from None
