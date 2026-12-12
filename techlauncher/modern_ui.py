"""Экспериментальная оболочка Qt; команды выполняет основной лаунчер."""

import sys

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QPainter, QPainterPath, QPixmap
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import (QApplication, QFrame, QGridLayout, QHBoxLayout, QLabel,
                             QMainWindow, QPushButton, QScrollArea, QStackedWidget,
                             QVBoxLayout, QWidget)

STYLE = """
QMainWindow, QWidget#shell, QWidget#content { background: #0e1520; color: #edf4fb; }
QFrame#sidebar { background: #131e2b; border: 0; border-right: 1px solid #293849; }
QFrame#hero { background: #193b3c; border: 1px solid #31615a; border-radius: 18px; }
QFrame#card { background: #192635; border: 1px solid #2a3c4f; border-radius: 14px; }
QFrame#card:hover { border: 1px solid #6cbea5; }
QLabel { color: #edf4fb; border: 0; background: transparent; }
QLabel#brand { font-size: 20px; font-weight: 800; color: #8de6bd; }
QLabel#eyebrow { color: #8de6bd; font-size: 10px; font-weight: 700; letter-spacing: 1px; }
QLabel#title { font-size: 29px; font-weight: 800; }
QLabel#section { font-size: 19px; font-weight: 700; }
QLabel#cardtitle { font-size: 16px; font-weight: 700; }
QLabel#muted { color: #afc0d0; font-size: 12px; }
QLabel#tile { color: #b7f4d8; background: #28564d; border-radius: 12px; font-size: 18px; font-weight: 800; }
QPushButton { color: #e7f1f8; background: #293d50; border: 0; border-radius: 9px; padding: 10px 15px; font-weight: 600; }
QPushButton:hover { background: #38536a; }
QPushButton#primary { color: #0e251c; background: #8ce2b7; font-weight: 700; }
QPushButton#primary:hover { background: #adefc9; }
QPushButton#nav { background: transparent; color: #c1d0df; text-align: left; padding: 11px 12px; }
QPushButton#nav:checked { background: #28443e; color: #b7f4d8; }
QPushButton#nav:hover { background: #263c4b; }
QScrollArea { border: 0; background: transparent; }
"""

ICON_URLS = {
    "Minecraft": "https://minecraft.wiki/images/Grass_Block_JE7_BE6.png",
    "SCP: Containment Breach": "https://raw.githubusercontent.com/Regalis11/scpcb/master/GFX/map/Logo_of_the_SCP_Foundation.png",
    "OBS Studio": "https://dl.flathub.org/media/icons/128x128/com.obsproject.Studio.png",
    "Telegram": "https://dl.flathub.org/media/icons/128x128/org.telegram.desktop.png",
}
_network = None


def load_icon(widget, name):
    global _network
    url = ICON_URLS.get(name)
    if not url:
        return
    if _network is None:
        _network = QNetworkAccessManager(QApplication.instance())
    request = QNetworkRequest(QUrl(url))
    request.setRawHeader(b"User-Agent", b"TechLauncher/1")
    reply = _network.get(request)
    def finished():
        try:
            if reply.error() != QNetworkReply.NetworkError.NoError or reply.url().host() != QUrl(url).host() or reply.bytesAvailable() > 1024 * 1024:
                return
            original = QPixmap()
            if not original.loadFromData(reply.readAll()):
                return
            image = original.scaled(46, 46, Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation)
            rounded = QPixmap(46, 46)
            rounded.fill(Qt.GlobalColor.transparent)
            painter = QPainter(rounded)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            mask = QPainterPath()
            mask.addRoundedRect(0, 0, 46, 46, 12, 12)
            painter.setClipPath(mask)
            painter.drawPixmap((46 - image.width()) // 2, (46 - image.height()) // 2, image)
            painter.end()
            widget.setPixmap(rounded)
        except RuntimeError:
            pass
        finally:
            reply.deleteLater()
    reply.finished.connect(finished)


def send(action):
    print("TECHLAUNCHER_ACTION " + action, flush=True)


def label(text, style=None, wrap=False):
    item = QLabel(text)
    if style:
        item.setObjectName(style)
    item.setWordWrap(wrap)
    return item


def button(text, action, primary=False):
    item = QPushButton(text)
    if primary:
        item.setObjectName("primary")
    item.clicked.connect(lambda: send(action))
    return item


def card(name, badge, summary, actions):
    frame = QFrame()
    frame.setObjectName("card")
    frame.setMinimumWidth(0)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(18, 18, 18, 18)
    layout.setSpacing(10)
    top = QHBoxLayout()
    icon = label(badge, "tile")
    icon.setFixedSize(46, 46)
    icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
    load_icon(icon, name)
    top.addWidget(icon)
    top.addSpacing(4)
    title_box = QVBoxLayout()
    title_box.addWidget(label(name, "cardtitle", True))
    title_box.addWidget(label(summary, "muted", True))
    top.addLayout(title_box, 1)
    layout.addLayout(top)
    layout.addStretch(1)
    row = QHBoxLayout()
    for text, action, primary in actions:
        row.addWidget(button(text, action, primary))
    layout.addLayout(row)
    return frame


def grid_page(title, description, entries):
    page = QWidget()
    page.setObjectName("content")
    content = QVBoxLayout(page)
    content.setContentsMargins(30, 25, 30, 25)
    content.setSpacing(14)
    content.addWidget(label(title, "title"))
    content.addWidget(label(description, "muted", True))
    grid = QGridLayout()
    grid.setSpacing(12)
    for index, entry in enumerate(entries):
        grid.addWidget(card(*entry), index // 2, index % 2)
    grid.setColumnStretch(0, 1)
    grid.setColumnStretch(1, 1)
    content.addLayout(grid)
    content.addStretch(1)
    return page


GAMES = [
    ("Minecraft", "MC", "Миры, версии и моды", [("Настроить и играть", "game_minecraft", True)]),
    ("SCP: Containment Breach", "SCP", "Игра, копии и моды", [("Настроить и играть", "game_scp", True)]),
]
APPS = [
    ("OBS Studio", "OBS", "Запись видео и трансляции", [("Установить", "install_obs", False), ("Запустить", "run_obs", True)]),
    ("Telegram", "TG", "Сообщения и звонки", [("Установить", "install_telegram", False), ("Запустить", "run_telegram", True)]),
    ("Hiddify", "H", "Прокси и подключение по подписке", [("Установить", "install_hiddify", False), ("Запустить", "run_hiddify", True)]),
]


class Window(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("TechLauncher — новое окно")
        self.resize(1060, 700)
        self.setMinimumSize(760, 560)
        shell = QWidget()
        shell.setObjectName("shell")
        self.setCentralWidget(shell)
        row = QHBoxLayout(shell)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(190)
        nav = QVBoxLayout(sidebar)
        nav.setContentsMargins(18, 24, 18, 20)
        nav.addWidget(label("TECH\nLAUNCHER", "brand"))
        nav.addSpacing(30)
        self.pages = QStackedWidget()
        self.nav_buttons = []
        for index, title in enumerate(("Главная", "Игры", "Приложения")):
            item = QPushButton(title)
            item.setObjectName("nav")
            item.setCheckable(True)
            item.clicked.connect(lambda checked=False, selected=index: self.select_page(selected))
            nav.addWidget(item)
            self.nav_buttons.append(item)
        nav.addStretch(1)
        nav.addWidget(label("ПРОБНАЯ ВЕРСИЯ", "eyebrow"))
        nav.addWidget(label("Настройки и журнал доступны в основном окне.", "muted", True))
        nav.addWidget(button("Основное окно", "show_main"))
        row.addWidget(sidebar)
        row.addWidget(self.pages, 1)
        self.pages.addWidget(self.home_page())
        self.pages.addWidget(self.wrap(grid_page("Игры", "Выберите игру, чтобы открыть настройки и запуск.", GAMES)))
        self.pages.addWidget(self.wrap(grid_page("Приложения", "Установка и запуск через личный каталог лаунчера.", APPS)))
        self.select_page(0)

    def select_page(self, index):
        self.pages.setCurrentIndex(index)
        for i, item in enumerate(self.nav_buttons):
            item.setChecked(i == index)

    @staticmethod
    def wrap(page):
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def home_page(self):
        page = QWidget()
        page.setObjectName("content")
        content = QVBoxLayout(page)
        content.setContentsMargins(30, 25, 30, 25)
        content.setSpacing(16)
        content.addWidget(label("ТВОЁ ПРОСТРАНСТВО", "eyebrow"))
        content.addWidget(label("Игры и приложения", "title"))
        content.addWidget(label("Игры, приложения и нужные инструменты — рядом.", "muted"))
        hero = QFrame()
        hero.setObjectName("hero")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(24, 20, 24, 20)
        hero_layout.addWidget(label("КАТАЛОГ", "eyebrow"))
        hero_layout.addWidget(label("Найди что-то новое", "section"))
        hero_layout.addWidget(label("Игры и приложения из Flathub в одном месте.", "muted", True))
        hero_button = button("Открыть Flathub", "flathub", True)
        hero_layout.addWidget(hero_button, alignment=Qt.AlignmentFlag.AlignLeft)
        content.addWidget(hero)
        content.addWidget(label("Быстрый доступ", "section"))
        cards = QGridLayout()
        cards.setSpacing(12)
        cards.addWidget(card(*GAMES[0]), 0, 0)
        cards.addWidget(card(*GAMES[1]), 0, 1)
        cards.setColumnStretch(0, 1)
        cards.setColumnStretch(1, 1)
        content.addLayout(cards)
        content.addStretch(1)
        return self.wrap(page)


def main():
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = Window()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
