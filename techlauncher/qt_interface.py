"""Независимый Qt-интерфейс TechLauncher. Функции работают через общие модули."""

import argparse
import html
import os
import re
import subprocess
import sys
import threading
import webbrowser
from collections import deque
from pathlib import Path

from PyQt6.QtCore import QObject, QSize, QTimer, QUrl, Qt, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout,
                             QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                             QListView, QListWidget, QListWidgetItem, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar,
                             QPushButton, QScrollArea, QSpinBox, QStackedWidget, QTextBrowser, QVBoxLayout, QWidget)

from . import LauncherError, backups, browser_exp, browser_graphical, doctor, flatpak_exp, flathub_catalog, hiddify_app, moddb, personal_sync, scpcb, wine
from .mc import auth as mc_auth, launch as mc_launch, modrinth, versions as mc_versions
from .modern_ui import STYLE, label, load_icon
from .paths import Layout, Settings

OFFLINE = "Офлайн-ник"


class Events(QObject):
    log = pyqtSignal(str)
    done = pyqtSignal(object, object, object)
    invoke = pyqtSignal(object, object)
    progress = pyqtSignal(str, int, int, int, int)


def action_button(title, callback, primary=False):
    result = QPushButton(title)
    if primary:
        result.setObjectName("primary")
    result.clicked.connect(callback)
    return result


def page(title, subtitle=""):
    view = QWidget()
    view.setObjectName("content")
    layout = QVBoxLayout(view)
    layout.setContentsMargins(30, 25, 30, 25)
    layout.setSpacing(12)
    layout.addWidget(label(title, "title", True))
    if subtitle:
        layout.addWidget(label(subtitle, "muted", True))
    return view, layout


class Launcher(QMainWindow):
    def __init__(self, layout):
        super().__init__()
        self.layout = layout
        self.settings = Settings(layout)
        self.events = Events(self)
        self.events.log.connect(self._append_log)
        self.events.done.connect(self._task_done)
        self.events.invoke.connect(lambda fn, args: fn(*args))
        self.events.progress.connect(self._progress)
        self.busy = False
        self.cancel_login = False
        self.manifest = None
        self.personal_client = None
        self.video_stop = None
        self.scp_recent = deque(maxlen=150)
        self.scp_recent_lock = threading.Lock()
        self.transfer_restored = False
        self.catalog_progress = None
        self.catalog_status = None
        self.net = QNetworkAccessManager(self)
        self.setWindowTitle("TechLauncher")
        self.resize(1100, 760)
        self.setMinimumSize(760, 580)
        shell = QWidget()
        shell.setObjectName("shell")
        self.setCentralWidget(shell)
        body = QHBoxLayout(shell)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(180)
        nav = QVBoxLayout(sidebar)
        nav.setContentsMargins(18, 24, 18, 18)
        nav.addWidget(label("TECH\nLAUNCHER", "brand"))
        nav.addSpacing(20)
        self.stack = QStackedWidget()
        self.nav_buttons = []
        self.pages = []
        self.main_area = QVBoxLayout()
        self.main_area.setContentsMargins(12, 8, 12, 12)
        self.main_area.addWidget(self.stack, 1)
        self.status = label("Готово", "muted")
        self.main_area.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(5)
        self.main_area.addWidget(self.bar)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(3000)
        self.log_box.setMaximumHeight(100)
        self.log_box.setPlaceholderText("Здесь появятся сообщения и ошибки")
        self.main_area.addWidget(self.log_box)
        body.addWidget(sidebar)
        body.addLayout(self.main_area, 1)
        builders = [("Главная", self._home), ("Minecraft", self._minecraft), ("SCP:CB", self._scp),
                    ("Приложения", self._apps), ("Диагностика", self._diagnostics), ("Перенос", self._transfer)]
        for index, (name, builder) in enumerate(builders):
            button = QPushButton(name)
            button.setObjectName("nav")
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, i=index: self.select(i))
            self.nav_buttons.append(button)
            nav.addWidget(button)
            view = builder()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setWidget(view)
            self.stack.addWidget(scroll)
        nav.addStretch(1)
        self.select(0)
        self._refresh_accounts()
        self._refresh_scp()
        self.task("Загрузка версий Minecraft", lambda: mc_versions.manifest(self.layout), self._versions_loaded)

    def select(self, index):
        self.stack.setCurrentIndex(index)
        for i, button in enumerate(self.nav_buttons):
            button.setChecked(i == index)

    def log(self, text):
        self.events.log.emit(str(text))

    def call(self, fn, *args):
        self.events.invoke.emit(fn, args)

    def progress(self, stage, done, total, files, total_files):
        self.events.progress.emit(stage, done, total, files, total_files)

    def _progress(self, stage, done, total, files, total_files):
        if self.bar.maximum() == 0:
            self.bar.setRange(0, 1000)
        ratio = done / total if total else files / max(1, total_files)
        self.bar.setValue(max(0, min(1000, int(ratio * 1000))))
        self.status.setText(f"{stage}: {self.bar.value() / 10:.0f}%")
        if self.catalog_progress is not None:
            self.catalog_progress.setRange(0, 1000)
            self.catalog_progress.setValue(self.bar.value())
            self.catalog_status.setText(self.status.text())

    def _append_log(self, text):
        self.log_box.appendPlainText(text)

    def task(self, status, work, callback=None):
        if self.busy:
            self.log("Дождитесь завершения предыдущего действия")
            return False
        self.busy = True
        self.status.setText(status + "…")
        self.bar.setRange(0, 0)
        if self.catalog_progress is not None:
            self.catalog_status.setText(status + "…")
            self.catalog_progress.setRange(0, 0)
        def execute():
            try:
                result = work()
                self.events.done.emit(result, None, callback)
            except Exception as e:
                self.events.done.emit(None, str(e), callback)
        threading.Thread(target=execute, daemon=True).start()
        return True

    def _task_done(self, result, error, callback):
        self.busy = False
        previous_status = self.status.text()
        self.bar.setRange(0, 1000)
        self.bar.setValue(0)
        self.status.setText("Ошибка" if error else "Готово")
        if self.catalog_progress is not None:
            self.catalog_progress.setRange(0, 1000)
            self.catalog_progress.setValue(0)
            self.catalog_status.setText(self.status.text())
        if error:
            self.log("ОШИБКА: " + error)
            if "SCP:CB" in previous_status:
                with self.scp_recent_lock:
                    self.scp_recent.append("Ошибка: " + error)
            QMessageBox.critical(self, "TechLauncher", error)
        elif callback:
            try:
                callback(result)
            except Exception as e:
                self.log("ОШИБКА: " + str(e))
                QMessageBox.critical(self, "TechLauncher", str(e))

    @staticmethod
    def _row(*widgets):
        row = QHBoxLayout()
        for widget in widgets:
            row.addWidget(widget)
        row.addStretch(1)
        return row

    def _home(self):
        view, layout = page("Игры и приложения", "Игры, приложения и нужные инструменты — рядом.")
        hero = QFrame()
        hero.setObjectName("hero")
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(22, 18, 22, 18)
        hero_layout.addWidget(label("КАТАЛОГ", "eyebrow"))
        hero_layout.addWidget(label("Найди что-то новое", "section"))
        hero_layout.addWidget(label("Игры и приложения из Flathub в одном месте.", "muted", True))
        hero_layout.addWidget(action_button("Открыть Flathub", self._flathub, True), alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(hero)
        layout.addWidget(label("Быстрый доступ", "section"))
        cards = QGridLayout()
        cards.setSpacing(12)
        cards.addWidget(self._card("Minecraft", "MC", "Миры, версии и моды", "Открыть", lambda: self.select(1)), 0, 0)
        cards.addWidget(self._card("SCP: Containment Breach", "SCP", "Игра, копии и моды", "Открыть", lambda: self.select(2)), 0, 1)
        cards.setColumnStretch(0, 1)
        cards.setColumnStretch(1, 1)
        layout.addLayout(cards)
        layout.addStretch(1)
        return view

    def _card(self, title, badge, summary, action, callback):
        frame = QFrame()
        frame.setObjectName("card")
        content = QVBoxLayout(frame)
        content.setContentsMargins(18, 18, 18, 18)
        row = QHBoxLayout()
        icon = label(badge, "tile")
        icon.setFixedSize(46, 46)
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        load_icon(icon, title)
        row.addWidget(icon)
        info = QVBoxLayout()
        info.addWidget(label(title, "cardtitle", True))
        info.addWidget(label(summary, "muted", True))
        row.addLayout(info, 1)
        content.addLayout(row)
        content.addWidget(action_button(action, callback, True))
        return frame

    def _minecraft(self):
        view, layout = page("Minecraft", "Версии, аккаунт, моды и миры")
        form = QFormLayout()
        self.mc_version = QComboBox()
        self.mc_version.setEditable(True)
        self.mc_version.addItem("release")
        self.mc_version.setCurrentText(self.settings.get("mc_version", "release"))
        self.mc_snapshots = QCheckBox("Показывать снимки")
        self.mc_snapshots.setChecked(bool(self.settings.get("snapshots", False)))
        self.mc_snapshots.toggled.connect(self._fill_versions)
        self.mc_account = QComboBox()
        self.mc_nick = QLineEdit(self.settings.get("username", ""))
        self.mc_ram = QSpinBox()
        self.mc_ram.setRange(1024, 16384)
        self.mc_ram.setSingleStep(1024)
        self.mc_ram.setValue(int(self.settings.get("ram", 2048)))
        form.addRow("Версия", self.mc_version)
        form.addRow("", self.mc_snapshots)
        form.addRow("Аккаунт", self.mc_account)
        form.addRow("Ник", self.mc_nick)
        form.addRow("Память, МБ", self.mc_ram)
        layout.addLayout(form)
        layout.addLayout(self._row(action_button("Играть", self._mc_play, True),
                                   action_button("Вход Microsoft", self._mc_login),
                                   action_button("Выйти из аккаунта", self._mc_logout)))
        layout.addLayout(self._row(action_button("Добавить мод .jar", self._mc_add_mod),
                                   action_button("Каталог модов", self._mc_catalog),
                                   action_button("Папка игры", lambda: self._open_folder(self.layout.mc_game))))
        layout.addLayout(self._row(action_button("Сохранить миры", lambda: self._backup("minecraft", False)),
                                   action_button("Восстановить миры", lambda: self._backup("minecraft", True))))
        layout.addStretch(1)
        return view

    def _scp(self):
        view, layout = page("SCP: Containment Breach", "Копии игры, моды и настройки Wine")
        form = QFormLayout()
        self.scp_instance = QComboBox()
        self.scp_resolution = QComboBox()
        self.scp_resolution.setEditable(True)
        self.scp_resolution.addItems(list(scpcb.RESOLUTIONS))
        self.scp_resolution.setCurrentText(self.settings.get("scp_resolution", "1280x720"))
        self.scp_fullscreen = QCheckBox("Полный экран")
        self.scp_fullscreen.setChecked(bool(self.settings.get("scp_fullscreen", False)))
        self.scp_skip = QCheckBox("Без встроенного окна настроек игры")
        self.scp_skip.setChecked(bool(self.settings.get("scp_skip_launcher", True)))
        form.addRow("Копия игры", self.scp_instance)
        form.addRow("Разрешение", self.scp_resolution)
        form.addRow("", self.scp_fullscreen)
        form.addRow("", self.scp_skip)
        layout.addLayout(form)
        layout.addLayout(self._row(action_button("Играть", self._scp_play, True),
                                   action_button("Скачать игру", self._scp_install),
                                   action_button("Импорт мода", self._scp_import)))
        layout.addLayout(self._row(action_button("Сохранить игру", lambda: self._backup("scp", False)),
                                   action_button("Восстановить игру", lambda: self._backup("scp", True)),
                                   action_button("Каталог модов", self._scp_catalog)))
        layout.addLayout(self._row(action_button("Проверенный мод", self._scp_known_mod)))
        if wine.needs_wine():
            layout.addLayout(self._row(action_button("Закрыть Wine", self._wine_kill),
                                       action_button("Обновить Wine", self._wine_install),
                                       action_button("Сбросить Wine", self._wine_reset)))
        layout.addStretch(1)
        return view

    def _apps(self):
        view, layout = page("Приложения", "Установка и запуск без системной установки")
        for title, app_id in (("OBS Studio", flatpak_exp.OBS_ID), ("Telegram", flatpak_exp.TELEGRAM_ID)):
            icon = label(title[:2], "tile")
            icon.setFixedSize(46, 46)
            icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
            load_icon(icon, title)
            layout.addLayout(self._row(icon, label(title, "cardtitle"),
                                       action_button("Установить", lambda checked=False, i=app_id, t=title: self._flatpak(i, t, "install")),
                                       action_button("Запустить", lambda checked=False, i=app_id, t=title: self._flatpak(i, t, "run"), True)))
        self.telegram_proxy = QCheckBox("Telegram: использовать прокси Hiddify")
        self.telegram_proxy.setChecked(bool(self.settings.get("telegram_hiddify_proxy", True)))
        self.telegram_port = QSpinBox()
        self.telegram_port.setRange(1, 65535)
        self.telegram_port.setValue(int(self.settings.get("telegram_hiddify_port", 12334)))
        layout.addLayout(self._row(self.telegram_proxy, label("Порт"), self.telegram_port))
        layout.addLayout(self._row(label("Hiddify", "cardtitle"),
                                   action_button("Установить", lambda: self.task("Установка Hiddify", lambda: hiddify_app.install(self.layout, self.log))),
                                   action_button("Запустить", lambda: self._background("Hiddify", lambda: hiddify_app.run(self.layout, self.log)), True)))
        layout.addLayout(self._row(action_button("Каталог Flathub", self._flathub),
                                   action_button("Графический браузер", self._browser),
                                   action_button("Текстовый браузер", self._text_browser)))
        layout.addStretch(1)
        return view

    def _diagnostics(self):
        view, layout = page("Диагностика", "Создайте отчёт и отправьте его текстом.")
        self.report_box = QPlainTextEdit()
        self.report_box.setReadOnly(True)
        layout.addLayout(self._row(action_button("Создать отчёт", self._doctor, True),
                                   action_button("Скопировать", self._copy_report),
                                   action_button("Сохранить", self._save_report)))
        layout.addWidget(self.report_box, 1)
        return view

    def _transfer(self):
        view, layout = page("Перенос данных", "Личный сервер и архивы")
        self.server_url = QLineEdit(self.settings.get("personal_server_url", "http://127.0.0.1:3055"))
        self.server_status = label("Не подключено", "muted")
        self.backup_mode = QComboBox()
        self.backup_mode.addItem("Быстро: сохранения и настройки", "quick")
        self.backup_mode.addItem("Полный архив", "full")
        layout.addWidget(self.server_url)
        layout.addLayout(self._row(action_button("Войти", self._server_login, True),
                                   action_button("Выйти", self._server_logout)))
        layout.addWidget(self.server_status)
        layout.addWidget(self.backup_mode)
        layout.addLayout(self._row(action_button("Сохранить на сервер", lambda: self._server_transfer(False)),
                                   action_button("Загрузить с сервера", lambda: self._server_transfer(True))))
        layout.addLayout(self._row(action_button("Папка записей OBS", self._video_folder),
                                   action_button("Видео на сервере", self._videos)))
        layout.addLayout(self._row(action_button("Создать архив", lambda: self._archive(False)),
                                   action_button("Восстановить архив", lambda: self._archive(True)),
                                   action_button("Яндекс Диск", lambda: webbrowser.open("https://disk.yandex.ru/client/disk"))))
        layout.addStretch(1)
        return view

    def _save_settings(self):
        if self.transfer_restored:
            return
        for key, value in (("username", self.mc_nick.text().strip()), ("mc_version", self.mc_version.currentText().strip()),
                           ("snapshots", self.mc_snapshots.isChecked()), ("ram", self.mc_ram.value()),
                           ("account", self.mc_account.currentText()), ("scp_instance", self.scp_instance.currentText()),
                           ("scp_resolution", self.scp_resolution.currentText()), ("scp_fullscreen", self.scp_fullscreen.isChecked()),
                           ("scp_skip_launcher", self.scp_skip.isChecked())):
            self.settings.set(key, value)
        self.settings.save()

    def closeEvent(self, event):
        self.cancel_login = True
        if self.video_stop:
            self.video_stop.set()
        self._save_settings()
        super().closeEvent(event)

    def _versions_loaded(self, manifest):
        self.manifest = manifest
        self._fill_versions()

    def _fill_versions(self):
        selected = self.mc_version.currentText()
        values = ["release"]
        if self.manifest:
            types = {"release", "snapshot"} if self.mc_snapshots.isChecked() else {"release"}
            values += [v["id"] for v in self.manifest["versions"] if v["type"] in types][:150]
        values += [v for v in mc_versions.installed(self.layout) if v not in values]
        self.mc_version.clear()
        self.mc_version.addItems(values)
        self.mc_version.setCurrentText(selected)

    def _refresh_accounts(self):
        selected = self.settings.get("account", OFFLINE)
        self.mc_account.clear()
        self.mc_account.addItems([OFFLINE] + [a.label for a in mc_auth.AccountStore(self.layout).accounts])
        if self.mc_account.findText(selected) >= 0:
            self.mc_account.setCurrentText(selected)

    def _refresh_scp(self, selected=None):
        selected = selected or self.settings.get("scp_instance", "")
        self.scp_instance.clear()
        self.scp_instance.addItems([i.name for i in scpcb.list_instances(self.layout)])
        if self.scp_instance.findText(selected) >= 0:
            self.scp_instance.setCurrentText(selected)

    @staticmethod
    def _popen_kwargs():
        return {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT, "universal_newlines": True, "errors": "replace",
                "creationflags": 0x08000000 if sys.platform == "win32" else 0}

    def _watch(self, process, name, minecraft=False):
        def watch():
            formatter = mc_launch.LogFormatter() if minecraft else None
            if process.stdout:
                for line in process.stdout:
                    if name == "SCP:CB":
                        with self.scp_recent_lock:
                            self.scp_recent.append(line.rstrip()[:1000])
                    for item in (formatter.feed(line) if formatter else [line]):
                        self.log(item)
            self.log(f"{name} завершилась с кодом {process.wait()}")
        threading.Thread(target=watch, daemon=True).start()

    def _mc_play(self):
        self._save_settings()
        name, nick, version, ram = self.mc_account.currentText(), self.mc_nick.text(), self.mc_version.currentText() or "release", self.mc_ram.value()
        cid = self.settings.get("msa_client_id")
        def work():
            if name == OFFLINE:
                account = mc_auth.offline(nick)
            else:
                account = next((a for a in mc_auth.AccountStore(self.layout).accounts if a.label == name), None)
                if account is None:
                    raise LauncherError("Аккаунт не найден")
                account = mc_auth.ensure_fresh(mc_auth.AccountStore(self.layout), account, cid)
            options = mc_launch.Options(memory_mb=ram)
            prepared = mc_launch.prepare(self.layout, version, options, self.progress, self.log)
            proc = mc_launch.start(self.layout, prepared, account, options, self._popen_kwargs())
            self._watch(proc, "Minecraft", True)
        self.task("Подготовка Minecraft", work)

    def _mc_login(self):
        cid = self.settings.get("msa_client_id")
        if not cid:
            cid, ok = QInputDialog.getText(self, "Вход Microsoft", "Azure Client ID приложения:")
            if not ok or not cid.strip():
                return
            self.settings.set("msa_client_id", cid.strip())
            self.settings.save()
        self.cancel_login = False
        def show_code(url, code):
            QApplication.clipboard().setText(code)
            webbrowser.open(url)
            QMessageBox.information(self, "Вход Microsoft", f"Откройте {url} и введите код {code}. Код скопирован.")
        def work():
            account = mc_auth.login(cid, lambda message, url, code: self.call(show_code, url, code),
                                    cancelled=lambda: self.cancel_login)
            mc_auth.AccountStore(self.layout).put(account)
            return account
        def done(account):
            self.settings.set("account", account.label)
            self._refresh_accounts()
        self.task("Вход Microsoft", work, done)

    def _mc_logout(self):
        name = self.mc_account.currentText()
        if name != OFFLINE:
            store = mc_auth.AccountStore(self.layout)
            for account in store.accounts:
                if account.label == name:
                    store.remove(account)
            self.settings.set("account", OFFLINE)
            self._refresh_accounts()

    def _mc_add_mod(self):
        path, _ = QFileDialog.getOpenFileName(self, "Выберите мод Minecraft", "", "Моды (*.jar)")
        if path:
            self.task("Добавление мода", lambda: backups.install_mod(Path(path), self.layout.mc_game / "mods"),
                      lambda result: self.log(f"Мод добавлен: {result}"))

    @staticmethod
    def _open_folder(path):
        from PyQt6.QtCore import QUrl
        from PyQt6.QtGui import QDesktopServices
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _scp_install(self):
        self.task("Скачивание SCP:CB", lambda: scpcb.install(self.layout, "latest", force=False,
                  progress=lambda b, t, f, tf: self.progress("SCP:CB", b, t, f, tf), log=self.log),
                  lambda inst: self._refresh_scp(inst.name))

    def _scp_import(self):
        path, _ = QFileDialog.getOpenFileName(self, "Архив с модом SCP:CB", "", "Архивы (*.zip *.7z *.rar *.tar.gz *.tar.xz);;Все файлы (*)")
        if not path:
            return
        name, ok = QInputDialog.getText(self, "Имя копии", "Короткое имя латиницей:")
        if ok and name.strip():
            self.task("Импорт мода", lambda: scpcb.import_path(self.layout, Path(path), name.strip(), log=self.log),
                      lambda inst: self._refresh_scp(inst.name))

    def _scp_play(self):
        self._save_settings()
        name = self.scp_instance.currentText()
        if not name:
            if QMessageBox.question(self, "SCP:CB", "Игра ещё не скачана. Скачать её?") == QMessageBox.StandardButton.Yes:
                self._scp_install()
            return
        need_wine = False
        if wine.needs_wine():
            try:
                wine.find_wine(self.layout)
            except LauncherError:
                if QMessageBox.question(self, "Wine", "Скачать переносной Wine без администратора?") != QMessageBox.StandardButton.Yes:
                    return
                need_wine = True
        try:
            width, height = (int(x) for x in self.scp_resolution.currentText().lower().split("x"))
            resolution = (width, height)
        except ValueError:
            resolution = None
        fullscreen, skip = self.scp_fullscreen.isChecked(), self.scp_skip.isChecked()
        with self.scp_recent_lock:
            self.scp_recent.clear()
            self.scp_recent.append(f"Запуск SCP:CB: {name}")
        def work():
            if need_wine:
                wine.install(self.layout, progress=lambda b, t, f, tf: self.progress("Wine", b, t, f, tf), log=self.log)
            inst = scpcb.get_instance(self.layout, name)
            proc = scpcb.start(self.layout, inst, resolution=resolution, fullscreen=fullscreen, skip_launcher=skip,
                               log=self.log, popen_kwargs=self._popen_kwargs())
            self._watch(proc, "SCP:CB")
        self.task("Запуск SCP:CB", work)

    def _wine_kill(self):
        self.task("Завершение Wine", lambda: wine.kill(wine.resolve(self.layout), self.layout.wine_prefix),
                  lambda done: self.log("Программы Wine закрыты" if done else "Запущенных программ Wine нет"))

    def _wine_install(self):
        self.task("Установка Wine", lambda: wine.install(self.layout,
                  progress=lambda b, t, f, tf: self.progress("Wine", b, t, f, tf), log=self.log))

    def _wine_reset(self):
        if QMessageBox.question(self, "Wine", "Сбросить папку настроек Wine? Сохранения игры не удаляются.") == QMessageBox.StandardButton.Yes:
            self.task("Сброс Wine", lambda: wine.reset_prefix(self.layout),
                      lambda done: self.log("Настройки Wine сброшены" if done else "Папки Wine ещё нет"))

    def _backup(self, game, restore):
        try:
            if game == "minecraft":
                path = self.layout.mc_game / "saves"
            else:
                name = self.scp_instance.currentText()
                if not name:
                    raise LauncherError("Сначала выберите установленную копию SCP:CB")
                path = scpcb.get_instance(self.layout, name).exe_path.parent / "Saves"
        except LauncherError as e:
            QMessageBox.critical(self, "Сохранения", str(e))
            return
        if restore:
            archive, _ = QFileDialog.getOpenFileName(self, "Выберите копию сохранений", "", "Архив ZIP (*.zip)")
            if not archive or QMessageBox.question(self, "Восстановление", "Закройте игру. Прежние сохранения будут оставлены рядом. Продолжить?") != QMessageBox.StandardButton.Yes:
                return
            self.task("Восстановление сохранений", lambda: backups.restore_saves(Path(archive), path, game),
                      lambda previous: self.log(f"Сохранения восстановлены; прежние: {previous}"))
        else:
            archive, _ = QFileDialog.getSaveFileName(self, "Куда сохранить копию", game + "-saves.zip", "Архив ZIP (*.zip)")
            if archive:
                self.task("Создание копии сохранений", lambda: backups.backup_saves(path, Path(archive), game),
                          lambda _: self.log("Копия сохранена: " + archive))

    def _background(self, name, operation):
        def work():
            try:
                operation()
            except Exception as e:
                self.log(f"{name}: {e}")
                self.call(QMessageBox.critical, self, name, str(e))
        threading.Thread(target=work, daemon=True).start()

    def _flatpak(self, app_id, title, action):
        prefix = flatpak_exp.workspace(self.layout) / "redos-prefix"
        prefix = prefix if prefix.is_dir() else None
        proxy = self.telegram_port.value() if app_id == flatpak_exp.TELEGRAM_ID and self.telegram_proxy.isChecked() and action == "run" else None
        self.settings.set("telegram_hiddify_proxy", self.telegram_proxy.isChecked())
        self.settings.set("telegram_hiddify_port", self.telegram_port.value())
        self.settings.save()
        def installation_log(message):
            self.log(message)
            found = re.findall(r"(?<!\d)(\d{1,3})\s*%", message)
            if found and int(found[-1]) <= 100:
                self.progress("Установка (текущий этап)", int(found[-1]), 100, 0, 0)
        def work():
            chosen = prefix
            if action == "install" and not flatpak_exp.find_binary(chosen):
                system = flatpak_exp._read("/etc/os-release").lower()
                if "redos" not in system and "red os" not in system:
                    raise LauncherError("Flatpak не найден; автоматическая подготовка доступна на РЕД ОС 8")
                chosen = flatpak_exp.prepare_redos(self.layout, log=installation_log)
            return flatpak_exp.app(self.layout, app_id, action, chosen, log=installation_log, capture=True, telegram_proxy_port=proxy)
        if action == "install":
            self.task("Установка " + title, work, lambda _: QMessageBox.information(self, title, "Установка завершена"))
        else:
            self._background(title, work)

    def _doctor(self):
        with self.scp_recent_lock:
            recent = "\n".join(self.scp_recent)
        self.task("Проверка компьютера", lambda: doctor.report(self.layout, recent), self.report_box.setPlainText)

    def _copy_report(self):
        if self.report_box.toPlainText():
            QApplication.clipboard().setText(self.report_box.toPlainText())
            self.status.setText("Отчёт скопирован")

    def _save_report(self):
        if not self.report_box.toPlainText():
            QMessageBox.information(self, "Диагностика", "Сначала создайте отчёт")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить отчёт", "techlauncher-diagnostics.txt", "Текст (*.txt)")
        if path:
            try:
                Path(path).write_text(self.report_box.toPlainText(), encoding="utf-8")
            except OSError as e:
                QMessageBox.critical(self, "Диагностика", str(e))

    def _server_login(self):
        try:
            url = self.server_url.text().strip()
            client = personal_sync.Client(url)
        except LauncherError as e:
            QMessageBox.critical(self, "Личный сервер", str(e))
            return
        username, ok = QInputDialog.getText(self, "Личный сервер", "Логин:")
        if not ok or not username:
            return
        password, ok = QInputDialog.getText(self, "Личный сервер", "Пароль:", QLineEdit.EchoMode.Password)
        if not ok:
            return
        def finish(_):
            self.personal_client = client
            self.settings.set("personal_server_url", url)
            self.settings.save()
            self.server_status.setText("Подключено к личному серверу")
            self._video_start()
        self.task("Вход на сервер", lambda: client.login(username, password), finish)

    def _server_logout(self):
        if self.video_stop:
            self.video_stop.set()
            self.video_stop = None
        client = self.personal_client
        self.personal_client = None
        self.server_status.setText("Не подключено")
        if client:
            self.task("Выход с сервера", client.logout)

    def _server_transfer(self, restore):
        client = self.personal_client
        if not client:
            QMessageBox.information(self, "Личный сервер", "Сначала войдите на сервер")
            return
        mode = self.backup_mode.currentData()
        if restore and QMessageBox.question(self, "Восстановление", "Закройте игры. Данные будут заменены, прежние папки сохранятся рядом. Продолжить?") != QMessageBox.StandardButton.Yes:
            return
        if not restore:
            self._save_settings()
        def done(_):
            if restore:
                self.transfer_restored = True
                QMessageBox.information(self, "Восстановлено", "Данные восстановлены. Перезапустите лаунчер.")
            else:
                QMessageBox.information(self, "Сохранено", "Копия сохранена на сервере.")
        self.task("Загрузка копии" if restore else "Создание и отправка копии",
                  lambda: personal_sync.restore(client, self.layout, mode) if restore else personal_sync.save(client, self.layout, mode), done)

    def _archive(self, restore):
        if restore:
            path, _ = QFileDialog.getOpenFileName(self, "Открыть архив", "", "Архив ZIP (*.zip)")
            if not path or QMessageBox.question(self, "Восстановление", "Закройте игры. Данные будут заменены, прежние папки сохранятся рядом. Продолжить?") != QMessageBox.StandardButton.Yes:
                return
            def done(_):
                self.transfer_restored = True
                QMessageBox.information(self, "Восстановлено", "Перезапустите лаунчер")
            self.task("Восстановление архива", lambda: backups.restore_transfer(self.layout, Path(path)), done)
        else:
            path, _ = QFileDialog.getSaveFileName(self, "Создать архив", "techlauncher-data.zip", "Архив ZIP (*.zip)")
            if path:
                self._save_settings()
                self.task("Создание архива", lambda: backups.create_transfer(self.layout, Path(path)),
                          lambda _: QMessageBox.information(self, "Архив", "Архив сохранён: " + path))

    def _video_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "Папка записей OBS")
        if folder:
            self.settings.set("video_folder", folder)
            self.settings.save()
            self._video_start()

    def _video_start(self):
        from . import video_watch
        import hashlib
        if self.video_stop:
            self.video_stop.set()
            self.video_stop = None
        folder = self.settings.get("video_folder", "")
        if not folder or self.personal_client is None or not sys.platform.startswith("linux"):
            return
        self.video_stop = threading.Event()
        server_id = hashlib.sha256(self.server_url.text().strip().encode("utf-8")).hexdigest()[:16]
        state = self.layout.main_dir / ("personal-video-uploads-" + server_id + ".json")
        threading.Thread(target=video_watch.watch, args=(folder, self.personal_client, self.video_stop, self.log, state), daemon=True).start()

    def _videos(self):
        client = self.personal_client
        if not client:
            QMessageBox.information(self, "Видео", "Сначала войдите на сервер")
            return
        def show(items):
            names = [item["name"] for item in items]
            if not names:
                QMessageBox.information(self, "Видео", "На сервере пока нет видео")
                return
            name, ok = QInputDialog.getItem(self, "Видео на сервере", "Выберите видео", names, 0, False)
            if not ok:
                return
            item = items[names.index(name)]
            path, _ = QFileDialog.getSaveFileName(self, "Сохранить видео", item["name"])
            if path:
                self.task("Скачивание видео", lambda: client.download_video(item, Path(path)),
                          lambda _: QMessageBox.information(self, "Видео", "Видео скачано"))
        self.task("Получение списка видео", client.list_videos, show)

    def _browser(self):
        packages = browser_graphical.workspace(self.layout) / "packages"
        if not packages.is_dir():
            self.task("Установка графического браузера", lambda: browser_graphical.install(self.layout, self.log),
                      lambda _: self._browser())
            return
        port = self.telegram_port.value()
        self._background("Браузер", lambda: browser_graphical.run(self.layout, self.log, port))

    def _text_browser(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Пробный текстовый браузер")
        dialog.resize(780, 560)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("Текст и ссылки; без JavaScript, изображений и форм.", "muted", True))
        address = QLineEdit("https://sheptun.duckdns.org/techlauncher")
        browser = QTextBrowser()
        browser.setOpenLinks(False)
        info = label("Введите адрес", "muted")
        layout.addWidget(address)
        layout.addWidget(info)
        layout.addWidget(browser, 1)
        def display(page):
            address.setText(page.url)
            info.setText(f"HTTP {page.status} · {page.content_type}")
            output = []
            for content, href in browser_exp.render(page):
                escaped = html.escape(content).replace("\n", "<br>")
                output.append(f'<a href="{html.escape(href, quote=True)}">{escaped}</a>' if href else escaped)
            browser.setHtml("".join(output))
        def navigate(url):
            self.task("Загрузка сайта", lambda: browser_exp.fetch(url), display)
        browser.anchorClicked.connect(lambda url: navigate(url.toString()))
        address.returnPressed.connect(lambda: navigate(address.text()))
        layout.addWidget(action_button("Открыть", lambda: navigate(address.text()), True))
        dialog.exec()

    def _flathub(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Каталог Flathub")
        dialog.resize(780, 560)
        box = QVBoxLayout(dialog)
        search = QLineEdit()
        search.setPlaceholderText("Название игры или приложения")
        listing = QListWidget()
        listing.setViewMode(QListView.ViewMode.IconMode)
        listing.setResizeMode(QListView.ResizeMode.Adjust)
        listing.setMovement(QListView.Movement.Static)
        listing.setGridSize(QSize(190, 132))
        listing.setIconSize(QSize(72, 72))
        listing.setWordWrap(True)
        state = {"page": 1, "pages": 1, "query": "", "items": []}
        caption = label("Загрузка…", "muted")
        box.addWidget(search)
        box.addWidget(listing, 1)
        box.addWidget(caption)
        self.catalog_status = label("Готово", "muted")
        self.catalog_progress = QProgressBar()
        self.catalog_progress.setRange(0, 1000)
        self.catalog_progress.setTextVisible(False)
        box.addWidget(self.catalog_status)
        box.addWidget(self.catalog_progress)
        def display(result):
            state.update(page=result["page"], pages=max(1, result["pages"]), items=result["items"])
            listing.clear()
            for item in state["items"]:
                row = QListWidgetItem(item["title"] + "\n" + item["author"])
                row.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                row.setToolTip(item["summary"])
                listing.addItem(row)
                image_url = QUrl(item.get("icon_url", ""))
                if image_url.scheme() == "https" and image_url.host() == "dl.flathub.org":
                    request = QNetworkRequest(image_url)
                    request.setRawHeader(b"User-Agent", b"TechLauncher/1")
                    reply = self.net.get(request)
                    def icon_loaded(target=row, response=reply):
                        try:
                            if response.error() == QNetworkReply.NetworkError.NoError and response.url().host() == "dl.flathub.org" and response.bytesAvailable() <= 2 * 1024 * 1024:
                                image = QPixmap()
                                if image.loadFromData(response.readAll()):
                                    target.setIcon(QIcon(image))
                        except RuntimeError:
                            pass
                        finally:
                            response.deleteLater()
                    reply.finished.connect(icon_loaded)
            caption.setText(f"Страница {state['page']} из {state['pages']}" if state["items"] else "Ничего не найдено")
        def load(number, query):
            state["query"] = query
            caption.setText("Загрузка…")
            if not self.task("Поиск Flathub", lambda: flathub_catalog.search(query, number), display):
                caption.setText("Дождитесь окончания операции и нажмите «Поиск»")
        def details():
            index = listing.currentRow()
            if index < 0 or index >= len(state["items"]):
                return
            item = state["items"][index]
            win = QDialog(dialog)
            win.setWindowTitle(item["title"])
            win.resize(550, 400)
            content = QVBoxLayout(win)
            content.addWidget(label(item["title"], "section", True))
            content.addWidget(label(item["author"] + (" · проверен Flathub" if item["verified"] else " · не подтверждён Flathub"), "muted", True))
            content.addWidget(label(item["summary"], "muted", True))
            description = QPlainTextEdit()
            description.setReadOnly(True)
            description.setPlainText(item["description"] or "Описание отсутствует")
            content.addWidget(description, 1)
            content.addLayout(self._row(action_button("Установить", lambda: self._flatpak(item["id"], item["title"], "install"), True),
                                        action_button("Запустить", lambda: self._flatpak(item["id"], item["title"], "run"))))
            win.exec()
        search.returnPressed.connect(lambda: load(1, search.text().strip()))
        listing.itemDoubleClicked.connect(lambda _: details())
        box.addLayout(self._row(action_button("Поиск", lambda: load(1, search.text().strip())),
                                action_button("Подробнее", details, True),
                                action_button("Назад", lambda: load(max(1, state["page"] - 1), state["query"])),
                                action_button("Далее", lambda: load(min(state["pages"], state["page"] + 1), state["query"]))))
        QTimer.singleShot(0, lambda: load(1, ""))
        dialog.exec()
        self.catalog_status = None
        self.catalog_progress = None

    def _mc_catalog(self):
        current = self.mc_version.currentText().strip()
        if current in ("", "release", "latest") and self.manifest:
            current = self.manifest.get("latest", {}).get("release", "")
        version, ok = QInputDialog.getText(self, "Моды Minecraft", "Версия Minecraft:", text=current)
        if not ok or not version.strip():
            return
        loader, ok = QInputDialog.getItem(self, "Моды Minecraft", "Загрузчик модов:", list(modrinth.LOADERS), 0, False)
        if not ok:
            return
        query, ok = QInputDialog.getText(self, "Modrinth", "Название мода (можно оставить пустым):")
        if not ok:
            return
        def show(hits):
            if not hits:
                QMessageBox.information(self, "Modrinth", "Моды не найдены")
                return
            hit = self._choose_project("Моды Minecraft — Modrinth", hits)
            if not hit:
                return
            info = hit.get("description", "")
            if QMessageBox.question(self, hit.get("title", "Мод"), f"{info}\n\nУстановить для {version} ({loader}) вместе с обязательными зависимостями?") != QMessageBox.StandardButton.Yes:
                return
            def work():
                files = modrinth.plan(hit["project_id"], version.strip(), loader)
                return modrinth.install(files, self.layout.mc_game / "mods")
            self.task("Установка мода", work, lambda files: self.log(f"Установлено файлов: {len(files)}"))
        self.task("Поиск Modrinth", lambda: modrinth.search(query, version.strip(), loader), show)

    def _scp_catalog(self):
        def show(hits):
            if not hits:
                QMessageBox.information(self, "ModDB", "Моды не найдены")
                return
            hit = self._choose_project("Моды SCP:CB — ModDB", hits)
            if not hit:
                return
            def show_files(files):
                if not files:
                    QMessageBox.information(self, "ModDB", "Файлы не найдены")
                    return
                names = [entry["title"] for entry in files]
                chosen, accepted = QInputDialog.getItem(self, "ModDB", "Выберите полный ZIP с игрой:", names, 0, False)
                if not accepted or QMessageBox.question(self, "Установка", "Скачать и установить выбранный файл как отдельную копию?") != QMessageBox.StandardButton.Yes:
                    return
                item = files[names.index(chosen)]
                self.task("Установка мода SCP:CB", lambda: moddb.install(item["url"], self.layout,
                          progress=lambda b, t, f, tf: self.progress("ModDB", b, t, f, tf), log=self.log),
                          lambda instance: self._refresh_scp(instance.name))
            self.task("Файлы ModDB", lambda: moddb.files(hit["url"]), show_files)
        self.task("Каталог ModDB", moddb.browse, show)

    def _scp_known_mod(self):
        item = scpcb.CATALOG_MODS[0]
        if QMessageBox.question(self, "Мод SCP:CB", f"Скачать {item['name']} и установить как отдельную игру?") != QMessageBox.StandardButton.Yes:
            return
        self.task("Установка мода SCP:CB", lambda: scpcb.install_catalog_mod(self.layout, item,
                  progress=lambda b, t, f, tf: self.progress("Мод SCP:CB", b, t, f, tf), log=self.log),
                  lambda instance: self._refresh_scp(instance.name))

    def _choose_project(self, title, hits):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.resize(720, 520)
        box = QVBoxLayout(dialog)
        listing = QListWidget()
        listing.setViewMode(QListView.ViewMode.IconMode)
        listing.setResizeMode(QListView.ResizeMode.Adjust)
        listing.setMovement(QListView.Movement.Static)
        listing.setGridSize(QSize(190, 132))
        listing.setIconSize(QSize(72, 72))
        listing.setWordWrap(True)
        details = QPlainTextEdit()
        details.setReadOnly(True)
        details.setMaximumHeight(110)
        for hit in hits:
            item = QListWidgetItem(hit.get("title", "Мод") + "\n" + hit.get("author", "Автор не указан"))
            item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            listing.addItem(item)
            url = QUrl(hit.get("icon_url", ""))
            if url.scheme() != "https" or url.host() not in ("cdn.modrinth.com", "media.moddb.com"):
                continue
            request = QNetworkRequest(url)
            request.setRawHeader(b"User-Agent", b"TechLauncher/1")
            reply = self.net.get(request)
            def loaded(target=item, response=reply, original_host=url.host()):
                try:
                    if response.error() == QNetworkReply.NetworkError.NoError and response.url().host() == original_host and response.bytesAvailable() <= 2 * 1024 * 1024:
                        image = QPixmap()
                        if image.loadFromData(response.readAll()):
                            target.setIcon(QIcon(image))
                except RuntimeError:
                    pass
                finally:
                    response.deleteLater()
            reply.finished.connect(loaded)
        listing.currentRowChanged.connect(lambda index: details.setPlainText(hits[index].get("description", "") if 0 <= index < len(hits) else ""))
        listing.itemDoubleClicked.connect(lambda _: dialog.accept())
        box.addWidget(listing, 1)
        box.addWidget(details)
        def open_page():
            from urllib.parse import urlparse
            index = listing.currentRow()
            if not 0 <= index < len(hits):
                return
            hit = hits[index]
            project = hit.get("project_id", "")
            url = "https://modrinth.com/mod/" + project if re.fullmatch(r"[A-Za-z0-9]{8}", project) else hit.get("url", "")
            parsed = urlparse(url)
            if parsed.scheme == "https" and parsed.hostname in ("modrinth.com", "www.moddb.com"):
                webbrowser.open(url)
        box.addLayout(self._row(action_button("Выбрать", dialog.accept, True),
                                action_button("Открыть страницу", open_page)))
        if hits:
            listing.setCurrentRow(0)
        if dialog.exec() == QDialog.DialogCode.Accepted and 0 <= listing.currentRow() < len(hits):
            return hits[listing.currentRow()]
        return None


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--main-dir", required=True)
    args = parser.parse_args(argv)
    app = QApplication(sys.argv[:1])
    app.setStyleSheet(STYLE + """
        QLineEdit, QComboBox, QSpinBox, QPlainTextEdit, QListWidget { background: #243447; color: #edf4fb; border: 1px solid #3c5265; border-radius: 6px; padding: 6px; }
        QDialog { background: #0e1520; }
        QCheckBox { color: #edf4fb; }
    """)
    window = Launcher(Layout(Path(args.main_dir)))
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
