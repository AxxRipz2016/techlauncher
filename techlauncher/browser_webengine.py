"""Графическое окно браузера. Запускается в отдельном процессе Qt."""

import sys
from pathlib import Path

from PyQt6.QtCore import QUrl
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWidgets import QApplication, QLineEdit, QMainWindow, QToolBar

from .browser_exp import checked_url


def main():
    app = QApplication(sys.argv[:1])
    profile_dir = Path(sys.argv[1])
    profile_dir.mkdir(parents=True, exist_ok=True)
    window = QMainWindow()
    mode = sys.argv[2] if len(sys.argv) > 2 else "обычная сеть"
    window.setWindowTitle("Пробный браузер — " + mode)
    window.resize(1100, 750)
    profile = QWebEngineProfile("techlauncher-experimental", window)
    profile.setPersistentStoragePath(str(profile_dir / "data"))
    profile.setCachePath(str(profile_dir / "cache"))
    view = QWebEngineView(window)
    page = QWebEnginePage(profile, view)
    view.setPage(page)
    window.setCentralWidget(view)
    toolbar = QToolBar(window)
    window.addToolBar(toolbar)
    toolbar.addAction("Назад", view.back)
    toolbar.addAction("Вперёд", view.forward)
    toolbar.addAction("Обновить", view.reload)
    address = QLineEdit(window)
    toolbar.addWidget(address)
    def navigate():
        try:
            view.setUrl(QUrl(checked_url(address.text())))
        except Exception as e:
            window.statusBar().showMessage(str(e))
    address.returnPressed.connect(navigate)
    toolbar.addAction("Открыть", navigate)
    view.urlChanged.connect(lambda url: address.setText(url.toString()))
    view.loadProgress.connect(lambda percent: window.statusBar().showMessage(f"Загрузка: {percent}%"))
    view.loadFinished.connect(lambda ok: window.statusBar().showMessage("Готово" if ok else "Не удалось загрузить страницу"))
    view.setUrl(QUrl("https://sheptun.duckdns.org/techlauncher"))
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
