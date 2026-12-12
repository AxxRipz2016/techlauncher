"""Окно лаунчера на tkinter (входит в Python, ставить ничего не нужно).

Долгие операции (загрузка, вход, запуск) выполняются в отдельном потоке, а
сообщения в окно передаются через очередь: tkinter можно трогать только из
главного потока.
"""

from __future__ import annotations

import os
import hashlib
import queue
import re
import subprocess
import sys
import threading
import traceback
from collections import deque
from pathlib import Path
from typing import Callable, List, Optional

from . import LauncherError, __version__, backups, browser_exp, browser_graphical, doctor, flatpak_exp, flathub_catalog, hiddify_app, moddb, personal_sync, scpcb, video_watch, wine
from .catalog_ui import Cards
from .mc import auth as mc_auth
from .mc import launch as mc_launch
from .mc import modrinth
from .mc import versions as mc_versions
from .paths import Layout, Settings

OFFLINE = "Офлайн-ник"
NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


def run(layout: Layout) -> int:
    try:
        import tkinter as tk
    except ImportError:
        print("Окно недоступно: в этом Python нет tkinter (пакет python3-tkinter).\n"
              "Запустите через start.py — он сам скачает переносной Python с окном.\n"
              "Или используйте команды: python3 -m techlauncher --help")
        return 1
    try:
        root = tk.Tk()
    except tk.TclError as e:
        print(f"Не удалось открыть окно ({e}). Используйте команды: python3 -m techlauncher --help")
        return 1
    App(root, layout)
    root.mainloop()
    return 0


def _fmt(n: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


class App:
    def __init__(self, root, layout: Layout):
        import tkinter as tk
        from tkinter import ttk

        self.tk, self.ttk = tk, ttk
        self.root = root
        self.layout = layout
        self.settings = Settings(layout)
        self.queue: "queue.Queue" = queue.Queue()
        self.busy = False
        self.cancel_login = False
        self.transfer_restored = False
        self.personal_client = None
        self.modern_process = None
        self.modern_starting = False
        self.video_stop = None
        self.scp_diagnostic = deque(maxlen=150)
        self.scp_diagnostic_lock = threading.Lock()
        self.diagnostic_report = ""
        self.manifest: Optional[dict] = None

        root.title(f"TechLauncher {__version__}")
        root.geometry("900x700")
        root.minsize(760, 600)
        root.configure(background="#111722")
        self._configure_style()

        header = ttk.Frame(root, padding=(22, 13, 22, 10), style="Header.TFrame")
        header.pack(fill="x")
        ttk.Label(header, text="TECH", style="BrandAccent.TLabel").pack(side="left")
        ttk.Label(header, text="LAUNCHER", style="Brand.TLabel").pack(side="left")
        ttk.Button(header, text="Новое окно Qt", command=self._open_modern_ui).pack(side="right", padx=(10, 0))
        ttk.Label(header, text="ИГРЫ  /  ПРИЛОЖЕНИЯ", style="HeaderMeta.TLabel").pack(side="right", padx=(12, 0))

        nb = ttk.Notebook(root)
        self.notebook = nb
        self.catalog_tab = ttk.Frame(nb, padding=(10, 8))
        self.doc_tab = ttk.Frame(nb, padding=(18, 16))
        self.transfer_tab = ttk.Frame(nb, padding=(18, 16))
        nb.add(self.catalog_tab, text="Каталог")
        nb.add(self.doc_tab, text="Проверка ПК")
        nb.add(self.transfer_tab, text="Перенос данных")
        self._build_catalog()
        self._build_mc()
        self._build_scp()
        self._build_doctor()
        self._build_transfer()
        for tab in (self.catalog_tab, self.mc_tab, self.scp_tab, self.doc_tab, self.transfer_tab):
            self._style_card(tab)

        bottom = ttk.Frame(root, padding=(22, 0, 22, 18))
        bottom.pack(side="bottom", fill="x")
        nb.pack(side="top", fill="both", expand=True, padx=22, pady=(0, 12))
        log_header = ttk.Frame(bottom)
        log_header.pack(fill="x", pady=(0, 6))
        ttk.Label(log_header, text="ЖУРНАЛ", style="Section.TLabel").pack(side="left")
        self.status = tk.StringVar(value="Готово")
        ttk.Label(log_header, textvariable=self.status, style="Status.TLabel").pack(side="right")
        self.progress_value = tk.DoubleVar(value=0)
        self.bar = ttk.Progressbar(bottom, mode="determinate", maximum=1000, variable=self.progress_value)
        self.bar.pack(fill="x", pady=(0, 8))
        frame = ttk.Frame(bottom)
        frame.pack(fill="both", expand=True)
        self.log_text = tk.Text(frame, height=4, wrap="word", state="disabled",
                                background="#1a2433", foreground="#d7e1ef",
                                insertbackground="#ffffff", relief="flat", borderwidth=0,
                                padx=12, pady=10, font=("TkFixedFont", 10))
        scroll = ttk.Scrollbar(frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.after(100, self._poll)
        self.run_task(self._load_versions, "Загрузка списка версий...")

    def _configure_style(self) -> None:
        style = self.ttk.Style(self.root)
        style.theme_use("clam")
        bg, panel, field = "#10151f", "#192230", "#263447"
        text, muted, accent = "#edf3fc", "#b3c2d4", "#70dfb0"
        style.configure(".", font=("TkDefaultFont", 10), background=bg, foreground=text)
        style.configure("TFrame", background=bg)
        style.configure("Header.TFrame", background=bg)
        style.configure("Brand.TLabel", background=bg, foreground=text,
                        font=("TkDefaultFont", 16, "bold"))
        style.configure("BrandAccent.TLabel", background=bg, foreground=accent,
                        font=("TkDefaultFont", 16, "bold"))
        style.configure("HeaderMeta.TLabel", background=bg, foreground=muted,
                        font=("TkDefaultFont", 9, "bold"))
        style.configure("Subtitle.TLabel", background=bg, foreground=muted)
        style.configure("Section.TLabel", background=bg, foreground=muted,
                        font=("TkDefaultFont", 9, "bold"))
        style.configure("Status.TLabel", background=bg, foreground=accent)
        style.configure("TNotebook", background=bg, borderwidth=0)
        style.configure("TNotebook.Tab", background="#253247", foreground=muted,
                        padding=(18, 10), borderwidth=0)
        style.map("TNotebook.Tab", background=[("selected", panel), ("active", "#304158")],
                  foreground=[("selected", text)])
        style.configure("TNotebook.Client", background=panel, borderwidth=0)
        style.layout("Content.TNotebook.Tab", [])
        style.configure("Content.TNotebook", background=panel, borderwidth=0)
        style.configure("Card.TFrame", background=panel)
        style.configure("Card.TLabel", background=panel, foreground=text)
        style.configure("Card.TCheckbutton", background=panel, foreground=text)
        style.map("Card.TCheckbutton", background=[("active", panel)], foreground=[("disabled", muted)])
        style.configure("Card.TRadiobutton", background=panel, foreground=text)
        style.map("Card.TRadiobutton", background=[("active", panel)], foreground=[("disabled", muted)])
        style.configure("TButton", padding=(12, 8), background="#304158", foreground=text,
                        borderwidth=0, focuscolor=accent)
        style.map("TButton", background=[("pressed", "#3e536d"), ("active", "#3e536d")],
                  foreground=[("disabled", muted)])
        style.configure("Accent.TButton", background="#58c99a", foreground="#10231b",
                        font=("TkDefaultFont", 10, "bold"))
        style.map("Accent.TButton", background=[("pressed", "#42b585"), ("active", "#79d9af")])
        style.configure("Catalog.TButton", background="#26384a", foreground="#e5eef7",
                        padding=(14, 8), anchor="w", font=("TkDefaultFont", 10, "bold"))
        style.map("Catalog.TButton", background=[("active", "#344c60"), ("pressed", "#344c60")])
        style.configure("CatalogSelected.TButton", background="#386457", foreground="#ffffff",
                        padding=(14, 8), anchor="w", font=("TkDefaultFont", 10, "bold"))
        style.map("CatalogSelected.TButton", background=[("active", "#477969")])
        for name in ("TEntry", "TCombobox", "TSpinbox"):
            style.configure(name, fieldbackground=field, foreground=text, padding=6,
                            borderwidth=0, arrowcolor=text)
            style.map(name, fieldbackground=[("readonly", field), ("disabled", "#202b39")],
                      foreground=[("readonly", text), ("disabled", muted)])
        style.configure("Horizontal.TProgressbar", background=accent, troughcolor=panel,
                        borderwidth=0, thickness=5)

    def _style_card(self, widget) -> None:
        if isinstance(widget, self.ttk.Frame):
            widget.configure(style="Card.TFrame")
        elif isinstance(widget, self.ttk.Label):
            widget.configure(style="Card.TLabel")
        elif isinstance(widget, self.ttk.Checkbutton):
            widget.configure(style="Card.TCheckbutton")
        elif isinstance(widget, self.ttk.Radiobutton):
            widget.configure(style="Card.TRadiobutton")
        for child in widget.winfo_children():
            self._style_card(child)

    # ------------------------------------------------------------ общее

    def log(self, msg: str) -> None:
        self.queue.put(("log", msg))

    def progress(self, stage: str, done: int, total: int, files: int, total_files: int) -> None:
        self.queue.put(("progress", stage, done, total, files, total_files))

    def call(self, fn: Callable, *args) -> None:
        """Выполнить fn в главном потоке (для обновления виджетов)."""
        self.queue.put(("call", fn, args))

    def run_task(self, fn: Callable, status: str) -> None:
        if self.busy:
            self.log("Подождите, предыдущее действие ещё выполняется")
            return
        self.busy = True
        self.status.set(status)

        def worker() -> None:
            try:
                fn()
                self.queue.put(("done", None))
            except LauncherError as e:
                if status in ("Запуск SCP:CB...", "Скачивание SCP:CB..."):
                    with self.scp_diagnostic_lock:
                        self.scp_diagnostic.append(f"Ошибка: {e}")
                self.queue.put(("done", str(e)))
            except Exception as e:  # noqa: BLE001
                if status in ("Запуск SCP:CB...", "Скачивание SCP:CB..."):
                    with self.scp_diagnostic_lock:
                        self.scp_diagnostic.append(f"Ошибка: {e}")
                self.log(traceback.format_exc())
                self.queue.put(("done", f"непредвиденная ошибка: {e!r}"))

        threading.Thread(target=worker, daemon=True).start()

    def _poll(self) -> None:
        try:
            while True:
                item = self.queue.get_nowait()
                kind = item[0]
                if kind == "log":
                    self._append(item[1])
                elif kind == "progress":
                    _, stage, done, total, files, total_files = item
                    frac = done / total if total else files / max(total_files, 1)
                    self.bar["value"] = int(frac * 1000)
                    self.status.set(f"{stage}: {_fmt(done)} из {_fmt(total)}, файлов {files}/{total_files}")
                elif kind == "flatpak_progress":
                    if self.bar["mode"] == "indeterminate":
                        self.bar.stop()
                        self.bar.configure(mode="determinate")
                    self.bar["value"] = item[1] * 10
                    self.status.set(f"Установка: {item[1]}% (текущий этап)")
                elif kind == "call":
                    item[1](*item[2])
                elif kind == "done":
                    self.busy = False
                    self.bar.stop()
                    self.bar.configure(mode="determinate")
                    self.bar["value"] = 0
                    if item[1]:
                        self.status.set("Ошибка")
                        self._append(f"ОШИБКА: {item[1]}")
                        from tkinter import messagebox
                        messagebox.showerror("TechLauncher", item[1])
                    else:
                        self.status.set("Готово")
        except queue.Empty:
            pass
        self.root.after(100, self._poll)

    def _append(self, msg: str) -> None:
        t = self.log_text
        t.configure(state="normal")
        t.insert("end", msg.rstrip() + "\n")
        lines = int(t.index("end-1c").split(".")[0])
        if lines > 3000:
            t.delete("1.0", f"{lines - 3000}.0")
        t.see("end")
        t.configure(state="disabled")

    def _watch(self, proc: subprocess.Popen, name: str, minecraft: bool = False) -> None:
        """Читать вывод игры в журнал, пока она работает (в отдельном потоке)."""
        def reader() -> None:
            fmt = mc_launch.LogFormatter() if minecraft else None
            if proc.stdout is not None:
                for line in proc.stdout:
                    if name == "SCP:CB":
                        with self.scp_diagnostic_lock:
                            self.scp_diagnostic.append(line.rstrip()[:1000])
                    for out in (fmt.feed(line) if fmt else [line]):
                        self.log(out)
            code = proc.wait()
            if name == "SCP:CB":
                with self.scp_diagnostic_lock:
                    self.scp_diagnostic.append(f"Игра завершилась с кодом {code}")
            self.log(f"{name} завершилась с кодом {code}")
        threading.Thread(target=reader, daemon=True).start()

    def _popen_kwargs(self) -> dict:
        return {"stdout": subprocess.PIPE, "stderr": subprocess.STDOUT,
                "universal_newlines": True, "errors": "replace", "creationflags": NO_WINDOW}

    @staticmethod
    def _open_folder(path: Path) -> None:
        path.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(path))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", str(path)])

    def _on_close(self) -> None:
        self.cancel_login = True
        if self.modern_process is not None and self.modern_process.poll() is None:
            self.modern_process.terminate()
        self._save_settings()
        self.root.destroy()

    def _show_legacy_game(self, index):
        self.notebook.select(self.catalog_tab)
        self.catalog_categories.select(0)
        self.select_game_catalog(index)
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _show_flathub_from_modern(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self._flathub_catalog()

    def _modern_action(self, action):
        actions = {
            "game_minecraft": lambda: self._show_legacy_game(0),
            "game_scp": lambda: self._show_legacy_game(1),
            "flathub": self._show_flathub_from_modern,
            "show_main": lambda: (self.root.deiconify(), self.root.lift(), self.root.focus_force()),
            "install_obs": self._obs_install,
            "run_obs": self._obs_run,
            "install_telegram": lambda: self._app_install(flatpak_exp.TELEGRAM_ID, "Telegram"),
            "run_telegram": lambda: self._app_run(flatpak_exp.TELEGRAM_ID, "Telegram"),
            "install_hiddify": self._hiddify_install,
            "run_hiddify": self._hiddify_run,
        }
        if action in actions:
            actions[action]()

    def _open_modern_ui(self):
        from tkinter import messagebox
        if self.modern_starting or (self.modern_process is not None and self.modern_process.poll() is None):
            self.log("Новое окно Qt уже открыто или запускается")
            return
        packages = browser_graphical.workspace(self.layout) / "packages"
        if not packages.is_dir():
            if self.busy:
                self.log("Подождите, предыдущее действие ещё выполняется")
                return
            self.modern_starting = True
            def prepare():
                try:
                    browser_graphical.install(self.layout, log=self.log)
                    self.call(self._start_modern_ui)
                finally:
                    self.modern_starting = False
            self.run_task(prepare, "Подготовка нового окна Qt...")
            return
        self._start_modern_ui()

    def _start_modern_ui(self):
        from tkinter import messagebox
        try:
            process = subprocess.Popen([sys.executable, "-u", "-m", "techlauncher.modern_ui"],
                                       env=browser_graphical.environment(self.layout), **self._popen_kwargs())
        except OSError as e:
            messagebox.showerror("Новое окно", f"Не удалось запустить Qt: {e}", parent=self.root)
            return
        self.modern_process = process
        def watch():
            for line in process.stdout:
                line = line.rstrip()
                if line.startswith("TECHLAUNCHER_ACTION "):
                    self.call(self._modern_action, line[len("TECHLAUNCHER_ACTION "):])
                elif line:
                    self.log("Qt: " + line)
            code = process.wait()
            if code:
                self.log(f"Новое окно Qt завершилось с кодом {code}. Проверьте журнал и системные библиотеки.")
                self.call(messagebox.showerror, "Новое окно", "Окно Qt не запустилось или завершилось с ошибкой. Подробности в журнале.")
        threading.Thread(target=watch, daemon=True).start()

    def _save_settings(self) -> None:
        if self.transfer_restored:
            return
        s = self.settings
        s.set("username", self.nick.get().strip())
        s.set("mc_version", self.version.get().strip())
        s.set("snapshots", bool(self.snapshots.get()))
        try:
            s.set("ram", int(self.ram.get()))
        except ValueError:
            pass
        s.set("account", self.account.get())
        s.set("scp_instance", self.scp_instance.get())
        s.set("scp_resolution", self.scp_res.get())
        s.set("scp_fullscreen", bool(self.scp_full.get()))
        s.set("scp_skip_launcher", bool(self.scp_skip.get()))
        s.save()

    # ------------------------------------------------------------ Minecraft

    def _catalog_icon(self, kind):
        """Небольшие встроенные значки, доступные без сети и дополнительных библиотек."""
        size = 40
        colors = {"minecraft": (77, 146, 98), "scp": (115, 129, 151),
                  "obs": (117, 108, 170), "telegram": (57, 155, 201), "hiddify": (78, 159, 141)}
        base = colors[kind]
        image = self.tk.PhotoImage(width=size, height=size)
        pixels = []
        for y in range(size):
            row = []
            for x in range(size):
                # Тёмные углы образуют круглый цветной значок.
                color = base if (x - 19.5) ** 2 + (y - 19.5) ** 2 < 19 ** 2 else (38, 56, 74)
                if kind == "minecraft" and 10 <= x < 30 and 10 <= y < 31:
                    color = (119, 190, 115) if y < 16 else (117, 81, 60)
                    if y >= 16 and (x // 4 + y // 4) % 3 == 0:
                        color = (157, 110, 76)
                elif kind == "scp":
                    distance = (x - 20) ** 2 + (y - 20) ** 2
                    if 65 <= distance <= 115 or (18 <= x <= 21 and 15 <= y <= 25) or (15 <= x <= 25 and 18 <= y <= 21):
                        color = (237, 243, 250)
                elif kind == "obs":
                    if any((x - cx) ** 2 + (y - cy) ** 2 < 27 for cx, cy in ((20, 12), (13, 24), (27, 24))) or (x - 20) ** 2 + (y - 20) ** 2 < 12:
                        color = (238, 241, 252)
                elif kind == "telegram":
                    if 10 <= x <= 30 and 11 <= y <= 29 and y >= 25 - (x - 10) // 2 and y <= 29 - (x - 10) // 2:
                        color = (242, 250, 255)
                elif kind == "hiddify":
                    if 11 <= x <= 29 and 10 <= y <= 28 and abs(x - 20) <= max(2, 14 - y // 2):
                        color = (221, 250, 240)
                        if 17 <= x <= 22 and 16 <= y <= 23:
                            color = base
                row.append("#%02x%02x%02x" % color)
            pixels.append("{" + " ".join(row) + "}")
        image.put(" ".join(pixels))
        for y in range(size):
            for x in range(size):
                if (x - 19.5) ** 2 + (y - 19.5) ** 2 >= 19 ** 2:
                    image.transparency_set(x, y, True)
        return image

    def _load_catalog_card_icon(self, button, url):
        def worker():
            try:
                import base64
                from urllib.parse import urlparse
                from urllib.request import Request, urlopen
                allowed = {"dl.flathub.org", "minecraft.wiki", "raw.githubusercontent.com"}
                if urlparse(url).scheme != "https" or urlparse(url).hostname not in allowed:
                    return
                with urlopen(Request(url, headers={"User-Agent": "TechLauncher/1"}), timeout=12) as response:
                    if urlparse(response.geturl()).hostname != urlparse(url).hostname:
                        return
                    data = response.read(1024 * 1024 + 1)
                if len(data) > 1024 * 1024:
                    return
                def display():
                    try:
                        if not button.winfo_exists():
                            return
                        photo = self.tk.PhotoImage(data=base64.b64encode(data))
                        factor = max(1, (max(photo.width(), photo.height()) + 39) // 40)
                        photo = photo.subsample(factor, factor)
                        button.configure(image=photo)
                        button.image = photo
                    except self.tk.TclError:
                        pass
                self.call(display)
            except Exception:
                pass
        threading.Thread(target=worker, daemon=True).start()

    def _build_catalog(self) -> None:
        ttk = self.ttk
        frame = self.catalog_tab
        browse = ttk.Frame(frame)
        browse.pack(fill="x", pady=(0, 5))
        ttk.Button(browse, text="Открыть каталог Flathub", command=self._flathub_catalog).pack(side="right")
        ttk.Button(browse, text="Пробный браузер", command=self._browser_window).pack(side="right", padx=(0, 8))
        ttk.Label(browse, text="Игры и приложения", font=("TkDefaultFont", 10, "bold")).pack(side="left")
        categories = ttk.Notebook(frame)
        self.catalog_categories = categories
        categories.pack(fill="both", expand=True)
        games = ttk.Frame(categories, padding=8)
        apps = ttk.Frame(categories, padding=12)
        categories.add(games, text="Игры")
        categories.add(apps, text="Приложения")
        game_cards = ttk.Frame(games)
        game_cards.pack(fill="x", pady=(0, 8))
        game_tabs = ttk.Notebook(games, style="Content.TNotebook")
        self.game_catalog_pages = game_tabs
        game_tabs.pack(fill="both", expand=True)
        self._catalog_icons = {kind: self._catalog_icon(kind) for kind in ("minecraft", "scp", "obs", "telegram", "hiddify")}
        game_buttons = []
        def select_game(index):
            game_tabs.select(index)
            for number, button in enumerate(game_buttons):
                button.configure(style="CatalogSelected.TButton" if number == index else "Catalog.TButton")
        self.select_game_catalog = select_game
        for index, title in enumerate(("Minecraft\nМиры и моды", "SCP: Containment Breach\nХоррор и модификации")):
            game_cards.columnconfigure(index, weight=1, uniform="games")
            button = ttk.Button(game_cards, text=title, style="Catalog.TButton",
                                image=self._catalog_icons[("minecraft", "scp")[index]], compound="left",
                                command=lambda number=index: select_game(number))
            button.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else 4, 4 if index == 0 else 0))
            game_buttons.append(button)
            self._load_catalog_card_icon(button, (
                "https://minecraft.wiki/images/Grass_Block_JE7_BE6.png",
                "https://raw.githubusercontent.com/Regalis11/scpcb/master/GFX/map/Logo_of_the_SCP_Foundation.png",
            )[index])
        def game_page(title):
            outer = ttk.Frame(game_tabs)
            canvas = self.tk.Canvas(outer, background="#1a2433", highlightthickness=0, borderwidth=0)
            scrollbar = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
            canvas.configure(yscrollcommand=scrollbar.set)
            scrollbar.pack(side="right", fill="y")
            canvas.pack(side="left", fill="both", expand=True)
            content = ttk.Frame(canvas, padding=(10, 8))
            item = canvas.create_window((0, 0), window=content, anchor="nw")
            content.bind("<Configure>", lambda event: canvas.configure(scrollregion=canvas.bbox("all")))
            canvas.bind("<Configure>", lambda event: canvas.itemconfigure(item, width=event.width))
            game_tabs.add(outer, text=title)
            return content
        self.mc_tab = game_page("Minecraft")
        self.scp_tab = game_page("SCP: Containment Breach")
        select_game(0)
        app_cards = ttk.Frame(apps)
        app_cards.pack(fill="x", pady=(0, 8))
        app_tabs = ttk.Notebook(apps, style="Content.TNotebook")
        self.app_catalog_pages = app_tabs
        app_tabs.pack(fill="both", expand=True)
        app_buttons = []
        def select_app(index):
            app_tabs.select(index)
            for number, button in enumerate(app_buttons):
                button.configure(style="CatalogSelected.TButton" if number == index else "Catalog.TButton")
        for index, (title, description, install, run) in enumerate((
            ("OBS Studio", "Запись экрана и трансляции · Flathub", self._obs_install, self._obs_run),
            ("Telegram", "Сообщения и звонки · Flathub", lambda: self._app_install(flatpak_exp.TELEGRAM_ID, "Telegram"),
             lambda: self._app_run(flatpak_exp.TELEGRAM_ID, "Telegram")),
            ("Hiddify", "Прокси-клиент · требуется своя подписка или профиль", self._hiddify_install, self._hiddify_run),
        )):
            app_cards.columnconfigure(index, weight=1, uniform="apps")
            subtitle = ("Запись видео", "Общение", "Прокси")[index]
            button = ttk.Button(app_cards, text=title + "\n" + subtitle, style="Catalog.TButton",
                                image=self._catalog_icons[("obs", "telegram", "hiddify")[index]], compound="left",
                                command=lambda number=index: select_app(number))
            button.grid(row=0, column=index, sticky="ew", padx=(0 if index == 0 else 4, 0 if index == 2 else 4))
            app_buttons.append(button)
            if title in ("OBS Studio", "Telegram"):
                app_id = flatpak_exp.OBS_ID if title == "OBS Studio" else flatpak_exp.TELEGRAM_ID
                self._load_catalog_card_icon(button, "https://dl.flathub.org/media/icons/128x128/" + app_id + ".png")
            page = ttk.Frame(app_tabs, padding=10)
            app_tabs.add(page, text=title)
            ttk.Label(page, text=title, font=("TkDefaultFont", 12, "bold")).pack(anchor="w")
            ttk.Label(page, text=description, wraplength=620).pack(anchor="w", pady=(3, 8))
            row = ttk.Frame(page)
            row.pack(anchor="w")
            ttk.Button(row, text="Установить", style="Accent.TButton", command=install).pack(side="left")
            ttk.Button(row, text="Запустить", command=run).pack(side="left", padx=8)
            if title == "Telegram":
                self.telegram_proxy = self.tk.BooleanVar(value=self.settings.get("telegram_hiddify_proxy", True))
                self.telegram_proxy_port = self.tk.StringVar(value=str(self.settings.get("telegram_hiddify_port", 12334)))
                options = ttk.Frame(page)
                options.pack(anchor="w", pady=(6, 0))
                ttk.Checkbutton(options, text="Прокси Hiddify", variable=self.telegram_proxy).pack(side="left")
                ttk.Label(options, text="Порт:").pack(side="left", padx=(10, 4))
                ttk.Entry(options, textvariable=self.telegram_proxy_port, width=7).pack(side="left")
                ttk.Label(page, text="Подключите Hiddify и подтвердите прокси в Telegram, если он спросит.",
                          wraplength=620).pack(anchor="w", pady=(4, 0))
            if title == "Hiddify":
                ttk.Label(page, text="Без администратора используйте режим прокси; системный VPN может требовать прав.",
                          wraplength=620).pack(anchor="w", pady=(8, 0))
        select_app(0)

    def _browser_window(self) -> None:
        tk, ttk = self.tk, self.ttk
        win = tk.Toplevel(self.root)
        win.title("Пробный браузер — TechLauncher")
        win.geometry("850x620")
        win.minsize(660, 450)
        win.configure(background="#111722")
        outer = ttk.Frame(win, padding=12)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="ПРОБНЫЙ БРАУЗЕР", style="Brand.TLabel").pack(anchor="w")
        graphic = ttk.Frame(outer)
        graphic.pack(fill="x", pady=(6, 0))
        def install_graphics():
            def task():
                browser_graphical.install(self.layout, log=self.log)
                self.call(status.set, "Графический движок установлен. Нажмите «Открыть графический браузер».")
            self.run_task(task, "Установка графического браузера...")
        def run_graphics():
            from tkinter import messagebox
            try:
                proxy_port = int(self.settings.get("telegram_hiddify_port", 12334))
            except (TypeError, ValueError):
                proxy_port = 12334
            def task():
                try:
                    browser_graphical.run(self.layout, log=self.log, proxy_port=proxy_port)
                except Exception as e:
                    self.log(f"Графический браузер: {e}")
                    self.call(messagebox.showerror, "Графический браузер", str(e))
            threading.Thread(target=task, daemon=True).start()
        ttk.Button(graphic, text="Установить графический движок", command=install_graphics).pack(side="left")
        ttk.Button(graphic, text="Открыть графический браузер", style="Accent.TButton", command=run_graphics).pack(side="left", padx=8)
        ttk.Label(outer, text="Текст и ссылки; без JavaScript, изображений и форм. Сеть и TLS не изменяются.",
                  wraplength=800).pack(anchor="w", pady=(2, 8))
        bar = ttk.Frame(outer)
        bar.pack(fill="x")
        address = tk.StringVar(value="https://sheptun.duckdns.org/techlauncher")
        entry = ttk.Entry(bar, textvariable=address)
        entry.pack(side="left", fill="x", expand=True)
        status = tk.StringVar(value="Введите адрес и нажмите «Открыть»")
        ttk.Label(outer, textvariable=status, wraplength=800).pack(anchor="w", pady=(8, 4))
        body = ttk.Frame(outer)
        body.pack(fill="both", expand=True)
        text = tk.Text(body, wrap="word", background="#1a2433", foreground="#edf3fc",
                       insertbackground="#ffffff", relief="flat", padx=12, pady=10)
        scroll = ttk.Scrollbar(body, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set, state="disabled")
        scroll.pack(side="right", fill="y")
        text.pack(side="left", fill="both", expand=True)
        generation = {"value": 0}
        def navigate(url):
            try:
                url = browser_exp.checked_url(url)
            except LauncherError as e:
                status.set(str(e))
                return
            generation["value"] += 1
            current = generation["value"]
            address.set(url)
            status.set("Загрузка...")
            def finish(page, parts, error):
                if not win.winfo_exists() or current != generation["value"]:
                    return
                if error:
                    status.set(error)
                    return
                address.set(page.url)
                status.set(f"HTTP {page.status} · {page.content_type} · Текстовый просмотр")
                text.configure(state="normal")
                text.delete("1.0", "end")
                for tag in text.tag_names():
                    if tag.startswith("link_"):
                        text.tag_delete(tag)
                for index, (part, href) in enumerate(parts):
                    if href:
                        tag = "link_" + str(index)
                        text.insert("end", part, tag)
                        text.tag_configure(tag, foreground="#70dfb0", underline=True)
                        text.tag_bind(tag, "<Button-1>", lambda event, target=href: navigate(target))
                    else:
                        text.insert("end", part)
                text.configure(state="disabled")
                text.yview_moveto(0)
            def worker():
                try:
                    page = browser_exp.fetch(url)
                    self.call(finish, page, browser_exp.render(page), None)
                except Exception as e:
                    self.call(finish, None, None, str(e))
            threading.Thread(target=worker, daemon=True).start()
        ttk.Button(bar, text="Открыть", command=lambda: navigate(address.get())).pack(side="left", padx=(8, 0))
        entry.bind("<Return>", lambda event: navigate(address.get()))

    def _flathub_catalog(self) -> None:
        tk, ttk = self.tk, self.ttk
        win = tk.Toplevel(self.root)
        win.title("Каталог Flathub — TechLauncher")
        win.geometry("850x650")
        win.minsize(660, 480)
        win.configure(background="#111722")
        outer = ttk.Frame(win, padding=16)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="КАТАЛОГ FLATHUB", style="Brand.TLabel").pack(anchor="w")
        ttk.Label(outer, text="Ищите игры и программы, открывайте карточку для установки.").pack(anchor="w", pady=(2, 8))
        install_status = ttk.Frame(outer)
        install_status.pack(fill="x", pady=(0, 7))
        ttk.Label(install_status, textvariable=self.status).pack(side="left", padx=(0, 10))
        ttk.Progressbar(install_status, maximum=1000, variable=self.progress_value).pack(side="left", fill="x", expand=True)
        controls = ttk.Frame(outer)
        controls.pack(fill="x")
        query = tk.StringVar()
        entry = ttk.Entry(controls, textvariable=query)
        entry.pack(side="left", fill="x", expand=True)
        info = tk.StringVar(value="Загрузка каталога...")
        page = {"number": 1, "total": 1, "query": "", "generation": 0}
        pagination = ttk.Frame(outer)
        pagination.pack(side="bottom", fill="x", pady=(8, 0))
        ttk.Label(pagination, textvariable=info).pack(side="left", fill="x", expand=True)
        cards = Cards(outer, self, lambda item: self._flathub_details(item, win))
        def load(number, term):
            page["generation"] += 1
            generation = page["generation"]
            info.set("Загрузка каталога...")
            def finish(result=None, error=None):
                if not win.winfo_exists() or generation != page["generation"]:
                    return
                if error:
                    info.set("Ошибка: " + error)
                    return
                page.update(number=result["page"], total=max(1, result["pages"]), query=term)
                cards.show(result["items"])
                info.set(f"Страница {page['number']} из {page['total']}" if result["items"] else "Ничего не найдено")
                cards.canvas.yview_moveto(0)
            def worker():
                try:
                    self.call(finish, flathub_catalog.search(term, number), None)
                except Exception as e:
                    self.call(finish, None, str(e))
            threading.Thread(target=worker, daemon=True).start()
        def search():
            load(1, query.get().strip())
        ttk.Button(controls, text="Найти", command=search).pack(side="left", padx=(8, 0))
        entry.bind("<Return>", lambda event: search())
        ttk.Button(pagination, text="←", command=lambda: load(max(1, page["number"] - 1), page["query"])).pack(side="left", padx=4)
        ttk.Button(pagination, text="→", command=lambda: load(min(page["total"], page["number"] + 1), page["query"])).pack(side="left")
        load(1, "")

    def _flathub_details(self, item, parent) -> None:
        win = self.tk.Toplevel(parent)
        win.title(item["title"] + " — Flathub")
        win.geometry("600x420")
        outer = self.ttk.Frame(win, padding=18)
        outer.pack(fill="both", expand=True)
        self.ttk.Label(outer, text=item["title"], font=("TkDefaultFont", 15, "bold"), wraplength=540).pack(anchor="w")
        label = "Разработчик: " + item["author"]
        label += " · проверен Flathub" if item["verified"] else " · не подтверждён Flathub"
        self.ttk.Label(outer, text=label, wraplength=540).pack(anchor="w", pady=(4, 8))
        self.ttk.Label(outer, text=item["summary"], wraplength=540).pack(anchor="w")
        text = self.tk.Text(outer, height=8, wrap="word", background="#1a2433", foreground="#edf3fc", relief="flat")
        text.pack(fill="both", expand=True, pady=10)
        text.insert("1.0", item["description"] or "Описание отсутствует.")
        text.configure(state="disabled")
        actions = self.ttk.Frame(outer)
        actions.pack(fill="x")
        self.ttk.Button(actions, text="Установить", style="Accent.TButton",
                        command=lambda: self._app_install(item["id"], item["title"])).pack(side="left")
        self.ttk.Button(actions, text="Запустить", command=lambda: self._app_run(item["id"], item["title"])).pack(side="left", padx=8)
        status = self.ttk.Frame(outer)
        status.pack(fill="x", pady=(8, 0))
        self.ttk.Label(status, textvariable=self.status).pack(side="left", padx=(0, 10))
        self.ttk.Progressbar(status, maximum=1000, variable=self.progress_value).pack(side="left", fill="x", expand=True)
        self.ttk.Label(outer, text="Подробности установки — в журнале главного окна.").pack(anchor="w", pady=(4, 0))

    def _obs_prefix(self):
        local = flatpak_exp.workspace(self.layout) / "redos-prefix"
        return local if local.is_dir() else None

    def _obs_install(self) -> None:
        self._app_install(flatpak_exp.OBS_ID, "OBS Studio")

    def _app_install(self, app_id, title) -> None:
        if self.busy:
            self.log("Подождите, предыдущее действие ещё выполняется")
            return
        def installation_log(message):
            self.log(message)
            matches = re.findall(r"(?<!\d)(\d{1,3})\s*%", message)
            if matches and int(matches[-1]) <= 100:
                self.queue.put(("flatpak_progress", int(matches[-1])))
        def task():
            if not sys.platform.startswith("linux"):
                raise LauncherError("Установка из каталога доступна только на Linux")
            prefix = self._obs_prefix()
            if not flatpak_exp.find_binary(prefix):
                os_release = flatpak_exp._read("/etc/os-release").lower()
                if "redos" not in os_release and "red os" not in os_release:
                    raise LauncherError("Flatpak не найден. Автоматическая подготовка доступна только для РЕД ОС 8.")
                self.log("Подготовка Flatpak для РЕД ОС: проверяю и распаковываю пакеты")
                prefix = flatpak_exp.prepare_redos(self.layout, log=installation_log)
            flatpak_exp.app(self.layout, app_id, "install", prefix, log=installation_log, capture=True)
            from tkinter import messagebox
            self.call(messagebox.showinfo, title, title + " установлено.")
        self.bar.configure(mode="indeterminate")
        self.bar.start(12)
        self.run_task(task, "Установка " + title + "...")

    def _obs_run(self) -> None:
        self._app_run(flatpak_exp.OBS_ID, "OBS Studio")

    def _app_run(self, app_id, title) -> None:
        from tkinter import messagebox
        proxy_port = None
        if app_id == flatpak_exp.TELEGRAM_ID:
            enabled = self.telegram_proxy.get()
            self.settings.set("telegram_hiddify_proxy", enabled)
            if enabled:
                try:
                    proxy_port = int(self.telegram_proxy_port.get())
                    if not 1 <= proxy_port <= 65535:
                        raise ValueError()
                except ValueError:
                    messagebox.showerror("Telegram", "Порт прокси должен быть числом от 1 до 65535.", parent=self.root)
                    return
                self.settings.set("telegram_hiddify_port", proxy_port)
            self.settings.save()
        def task():
            try:
                self.log("Запускаю " + title)
                if proxy_port is not None:
                    self.log(f"Telegram: предлагаю SOCKS5 127.0.0.1:{proxy_port}. Подключите Hiddify и подтвердите прокси в Telegram.")
                flatpak_exp.app(self.layout, app_id, "run", self._obs_prefix(), log=self.log, capture=True,
                                 telegram_proxy_port=proxy_port)
                self.log(title + " закрыт")
            except Exception as e:
                self.log(f"Не удалось запустить {title}: {e}")
                self.call(messagebox.showerror, title, str(e))
        threading.Thread(target=task, daemon=True).start()

    def _hiddify_install(self) -> None:
        def task():
            hiddify_app.install(self.layout, log=self.log)
            from tkinter import messagebox
            self.call(messagebox.showinfo, "Hiddify", "Hiddify скачан. Для подключения добавьте свою подписку или профиль.")
        self.run_task(task, "Установка Hiddify...")

    def _hiddify_run(self) -> None:
        from tkinter import messagebox
        def task():
            try:
                hiddify_app.run(self.layout, log=self.log)
            except Exception as e:
                self.log(f"Не удалось запустить Hiddify: {e}")
                self.call(messagebox.showerror, "Hiddify", str(e))
        threading.Thread(target=task, daemon=True).start()

    def _build_mc(self) -> None:
        tk, ttk, f, s = self.tk, self.ttk, self.mc_tab, self.settings
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="Версия:").grid(row=0, column=0, sticky="w", pady=3)
        self.version = tk.StringVar(value=s.get("mc_version", "release"))
        self.version_box = ttk.Combobox(f, textvariable=self.version)
        self.version_box.grid(row=0, column=1, sticky="ew", padx=6)
        self.snapshots = tk.BooleanVar(value=s.get("snapshots", False))
        ttk.Checkbutton(f, text="снапшоты", variable=self.snapshots,
                        command=self._fill_versions).grid(row=0, column=2, sticky="w")

        ttk.Label(f, text="Аккаунт:").grid(row=1, column=0, sticky="w", pady=3)
        self.account = tk.StringVar(value=s.get("account", OFFLINE))
        self.account_box = ttk.Combobox(f, textvariable=self.account, state="readonly")
        self.account_box.grid(row=1, column=1, sticky="ew", padx=6)
        self.account_box.bind("<<ComboboxSelected>>", lambda e: self._account_changed())
        ttk.Button(f, text="Войти через Microsoft", command=self._login).grid(row=1, column=2, sticky="ew")

        ttk.Label(f, text="Ник:").grid(row=2, column=0, sticky="w", pady=3)
        self.nick = tk.StringVar(value=s.get("username", ""))
        self.nick_entry = ttk.Entry(f, textvariable=self.nick)
        self.nick_entry.grid(row=2, column=1, sticky="ew", padx=6)
        ttk.Button(f, text="Выйти из аккаунта", command=self._logout).grid(row=2, column=2, sticky="ew")

        ttk.Label(f, text="Память, МБ:").grid(row=3, column=0, sticky="w", pady=3)
        self.ram = tk.StringVar(value=str(s.get("ram", 2048)))
        ttk.Spinbox(f, from_=1024, to=16384, increment=512, textvariable=self.ram,
                    width=8).grid(row=3, column=1, sticky="w", padx=6)

        buttons = ttk.Frame(f)
        buttons.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="▶  Играть", style="Accent.TButton", command=self._mc_play).pack(side="left", ipadx=20, ipady=4)
        ttk.Button(buttons, text="Папка игры (моды, сохранения)",
                   command=lambda: self._open_folder(self.layout.mc_game)).pack(side="left", padx=8)
        tools = ttk.Frame(f)
        tools.grid(row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))
        ttk.Button(tools, text="Добавить мод .jar", command=self._mc_add_mod).pack(side="left")
        ttk.Button(tools, text="Сохранить миры", command=lambda: self._backup_dialog("minecraft")).pack(side="left", padx=8)
        ttk.Button(tools, text="Восстановить миры", command=lambda: self._restore_dialog("minecraft")).pack(side="left")
        ttk.Button(buttons, text="Каталог модов", command=self._mc_catalog).pack(side="left")
        self._fill_accounts()

    def _mc_catalog(self) -> None:
        tk, ttk = self.tk, self.ttk
        win = tk.Toplevel(self.root)
        win.title("Каталог модов Minecraft — Modrinth")
        win.geometry("760x580")
        win.minsize(680, 500)
        win.configure(background="#111722")
        outer = ttk.Frame(win, padding=16)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="КАТАЛОГ MODRINTH", style="Brand.TLabel").pack(anchor="w")
        ttk.Label(outer, text="Выберите версию игры и установленный загрузчик модов.",
                  style="Subtitle.TLabel").pack(anchor="w", pady=(4, 12))
        filters = ttk.Frame(outer)
        filters.pack(fill="x")
        ttk.Label(filters, text="Версия").pack(side="left")
        current = self.version.get().strip()
        if current in ("", "release", "latest") and self.manifest:
            current = self.manifest.get("latest", {}).get("release", "")
        game_version = tk.StringVar(value=current if current not in ("release", "latest") else "")
        ttk.Entry(filters, textvariable=game_version, width=15).pack(side="left", padx=(6, 14))
        ttk.Label(filters, text="Загрузчик").pack(side="left")
        loader = tk.StringVar(value="fabric")
        ttk.Combobox(filters, textvariable=loader, values=modrinth.LOADERS,
                     state="readonly", width=12).pack(side="left", padx=6)
        search_row = ttk.Frame(outer)
        search_row.pack(fill="x", pady=(12, 8))
        query = tk.StringVar()
        entry = ttk.Entry(search_row, textvariable=query)
        entry.pack(side="left", fill="x", expand=True)
        info = tk.StringVar(value="Поиск покажет моды для выбранной версии и загрузчика.")
        state = {"hits": [], "version": "", "loader": ""}

        def open_mod(hit):
            details = tk.Toplevel(win)
            details.title(hit.get("title", "Мод"))
            details.geometry("580x420")
            details.configure(background="#111722")
            panel = ttk.Frame(details, padding=20)
            panel.pack(fill="both", expand=True)
            ttk.Label(panel, text=hit.get("title", "Мод"), style="Brand.TLabel", wraplength=520).pack(anchor="w")
            ttk.Label(panel, text="Автор: " + hit.get("author", "не указан"), style="Subtitle.TLabel").pack(anchor="w", pady=(6, 14))
            ttk.Label(panel, text=hit.get("description", "Описание отсутствует"), wraplength=520,
                      justify="left").pack(anchor="w")
            ttk.Label(panel, text=f"Minecraft {state['version']}  ·  {state['loader']}",
                      style="Subtitle.TLabel").pack(anchor="w", pady=14)
            ttk.Button(panel, text="Установить мод", style="Accent.TButton",
                       command=lambda: install_selected(hit)).pack(anchor="w")
            def open_site():
                import webbrowser
                webbrowser.open("https://modrinth.com/mod/" + hit["project_id"])
            ttk.Button(panel, text="Открыть полное описание на Modrinth", command=open_site).pack(anchor="w", pady=8)

        results = Cards(outer, self, open_mod)
        ttk.Label(outer, textvariable=info, style="Subtitle.TLabel", wraplength=700).pack(anchor="w", pady=8)

        def display(hits, version, loader_name):
            if not win.winfo_exists():
                return
            state.update(hits=hits, version=version, loader=loader_name)
            results.show(hits)
            info.set(f"Найдено: {len(hits)}" if hits else "Моды не найдены. Попробуйте другой запрос или версию.")

        def do_search(event=None):
            version, loader_name, term = game_version.get().strip(), loader.get(), query.get().strip()
            state["hits"] = []
            results.show([])
            info.set("Поиск модов...")
            def task():
                hits = modrinth.search(term, version, loader_name)
                self.call(display, hits, version, loader_name)
            self.run_task(task, "Поиск модов Modrinth...")

        def install_selected(hit):
            version, loader_name = state["version"], state["loader"]
            from tkinter import messagebox
            if not messagebox.askyesno("Установка мода", f"Установить {hit['title']} для Minecraft {version} ({loader_name})?\n\nНужен установленный загрузчик {loader_name}. Обязательные зависимости также будут скачаны.", parent=win):
                return
            def task():
                files = modrinth.plan(hit["project_id"], version, loader_name)
                installed = modrinth.install(files, self.layout.mc_game / "mods")
                self.log(f"Modrinth: {hit['title']}; установлено файлов: {len(installed)}")
                self.call(messagebox.showinfo, "Мод установлен", f"{hit['title']}: готово. Новых файлов: {len(installed)}.")
            self.run_task(task, "Установка мода и зависимостей...")

        ttk.Button(search_row, text="Найти", command=do_search).pack(side="left", padx=(8, 0))
        entry.bind("<Return>", do_search)
        entry.focus_set()
        if game_version.get():
            win.after(100, do_search)

    def _mc_add_mod(self) -> None:
        from tkinter import filedialog, messagebox
        path = filedialog.askopenfilename(title="Выберите мод Minecraft", filetypes=[("Моды Minecraft", "*.jar")])
        if not path:
            return
        def task() -> None:
            dest = backups.install_mod(Path(path), self.layout.mc_game / "mods")
            self.log(f"Мод добавлен: {dest.name}. Проверьте версию Minecraft и загрузчик модов.")
            self.call(messagebox.showinfo, "Мод добавлен", "Файл добавлен в папку mods. Для работы нужен совместимый загрузчик модов (например, Forge или Fabric) и подходящая версия Minecraft.")
        self.run_task(task, "Добавление мода...")

    def _saves_path(self, game: str) -> Path:
        if game == "minecraft":
            return self.layout.mc_game / "saves"
        name = self.scp_instance.get()
        if not name:
            raise LauncherError("Сначала выберите установленную копию SCP:CB")
        return scpcb.get_instance(self.layout, name).exe_path.parent / "Saves"

    def _backup_dialog(self, game: str) -> None:
        from tkinter import filedialog, messagebox
        try:
            source = self._saves_path(game)
        except LauncherError as e:
            messagebox.showerror("Сохранения", str(e), parent=self.root)
            return
        path = filedialog.asksaveasfilename(title="Куда сохранить копию", defaultextension=".zip",
                                            initialfile=f"{game}-saves.zip", filetypes=[("Архив ZIP", "*.zip")])
        if not path:
            return
        def task() -> None:
            backups.backup_saves(source, Path(path), game)
            self.log(f"Копия сохранений создана: {path}")
            self.call(messagebox.showinfo, "Готово", f"Копия сохранена:\n{path}")
        self.run_task(task, "Создание копии сохранений...")

    def _restore_dialog(self, game: str) -> None:
        from tkinter import filedialog, messagebox
        try:
            destination = self._saves_path(game)
        except LauncherError as e:
            messagebox.showerror("Сохранения", str(e), parent=self.root)
            return
        path = filedialog.askopenfilename(title="Выберите копию сохранений", filetypes=[("Архив ZIP", "*.zip")])
        if not path:
            return
        if not messagebox.askyesno("Восстановить сохранения", "Закройте игру перед восстановлением. Текущие сохранения будут оставлены в отдельной папке рядом. Продолжить?", parent=self.root):
            return
        def task() -> None:
            previous = backups.restore_saves(Path(path), destination, game)
            detail = f"Прежние сохранения: {previous}" if previous else "Сохранения восстановлены."
            self.log(detail)
            self.call(messagebox.showinfo, "Восстановление завершено", detail)
        self.run_task(task, "Восстановление сохранений...")

    def _load_versions(self) -> None:
        self.manifest = mc_versions.manifest(self.layout)
        if self.manifest is None:
            self.log("Нет связи с Mojang: доступны только установленные версии")
        self.call(self._fill_versions)
        self.call(self._fill_scp)

    def _fill_versions(self) -> None:
        installed = mc_versions.installed(self.layout)
        values: List[str] = ["release"]
        if self.manifest:
            types = {"release", "snapshot"} if self.snapshots.get() else {"release"}
            values += [v["id"] for v in self.manifest["versions"] if v["type"] in types][:150]
        values += [v for v in installed if v not in values]
        self.version_box["values"] = values

    def _fill_accounts(self) -> None:
        store = mc_auth.AccountStore(self.layout)
        values = [OFFLINE] + [a.label for a in store.accounts]
        self.account_box["values"] = values
        if self.account.get() not in values:
            self.account.set(OFFLINE)
        self._account_changed()

    def _account_changed(self) -> None:
        self.nick_entry.configure(state="normal" if self.account.get() == OFFLINE else "disabled")

    def _selected_account(self) -> mc_auth.Account:
        if self.account.get() == OFFLINE:
            return mc_auth.offline(self.nick.get())
        store = mc_auth.AccountStore(self.layout)
        for a in store.accounts:
            if a.label == self.account.get():
                return mc_auth.ensure_fresh(store, a, self.settings.get("msa_client_id"))
        raise LauncherError("аккаунт не найден, войдите заново")

    def _mc_play(self) -> None:
        self._save_settings()
        try:
            ram = int(self.ram.get())
        except ValueError:
            ram = 2048
        version = self.version.get().strip() or "release"
        opts = mc_launch.Options(memory_mb=ram)

        def task() -> None:
            account = self._selected_account()
            prep = mc_launch.prepare(self.layout, version, opts, self.progress, self.log)
            self.log(f"Запуск Minecraft {prep.version_id} как {account.label}")
            proc = mc_launch.start(self.layout, prep, account, opts, self._popen_kwargs())
            self.call(self._fill_versions)
            self._watch(proc, "Minecraft", minecraft=True)

        self.run_task(task, f"Подготовка Minecraft {version}...")

    def _login(self) -> None:
        from tkinter import simpledialog
        cid = self.settings.get("msa_client_id")
        if not cid:
            cid = simpledialog.askstring(
                "Вход через Microsoft",
                "Нужен Azure Client ID приложения, одобренного Mojang\n"
                "(как получить — в README, раздел «Вход через Microsoft»).\n\nClient ID:",
                parent=self.root)
            if not cid:
                return
            self.settings.set("msa_client_id", cid.strip())
            self.settings.save()
        self.cancel_login = False

        def task() -> None:
            acc = mc_auth.login(self.settings.get("msa_client_id"),
                                lambda m, url, code: self.call(self._show_code, url, code),
                                cancelled=lambda: self.cancel_login)
            mc_auth.AccountStore(self.layout).put(acc)
            self.log(f"Вход выполнен: {acc.username}. На общем ПК не забудьте «Выйти из аккаунта».")
            self.call(self._after_login, acc.label)

        self.run_task(task, "Вход через Microsoft...")

    def _show_code(self, url: str, code: str) -> None:
        tk, ttk = self.tk, self.ttk
        win = tk.Toplevel(self.root)
        win.title("Вход через Microsoft")
        win.transient(self.root)
        ttk.Label(win, text=f"1. Откройте {url}\n2. Введите код:", padding=10).pack()
        entry = ttk.Entry(win, font=("TkFixedFont", 18), justify="center")
        entry.insert(0, code)
        entry.configure(state="readonly")
        entry.pack(padx=10, fill="x")
        self.root.clipboard_clear()
        self.root.clipboard_append(code)
        ttk.Label(win, text="(код уже скопирован)", padding=4).pack()
        row = ttk.Frame(win, padding=10)
        row.pack()

        def open_browser() -> None:
            import webbrowser
            webbrowser.open(url)

        def cancel() -> None:
            self.cancel_login = True
            win.destroy()

        ttk.Button(row, text="Открыть браузер", command=open_browser).pack(side="left", padx=4)
        ttk.Button(row, text="Отмена", command=cancel).pack(side="left", padx=4)
        self.code_window = win
        open_browser()

    def _after_login(self, label: str) -> None:
        win = getattr(self, "code_window", None)
        if win is not None and win.winfo_exists():
            win.destroy()
        self._fill_accounts()
        self.account.set(label)
        self._account_changed()

    def _logout(self) -> None:
        if self.account.get() == OFFLINE:
            return
        store = mc_auth.AccountStore(self.layout)
        for a in store.accounts:
            if a.label == self.account.get():
                store.remove(a)
                self.log(f"Выход выполнен: токены {a.username} удалены с этого компьютера")
        self.account.set(OFFLINE)
        self._fill_accounts()

    # ------------------------------------------------------------ SCP:CB

    def _build_scp(self) -> None:
        tk, ttk, f, s = self.tk, self.ttk, self.scp_tab, self.settings
        f.columnconfigure(1, weight=1)

        ttk.Label(f, text="Копия игры:").grid(row=0, column=0, sticky="w", pady=3)
        self.scp_instance = tk.StringVar(value=s.get("scp_instance", ""))
        self.scp_box = ttk.Combobox(f, textvariable=self.scp_instance, state="readonly")
        self.scp_box.grid(row=0, column=1, sticky="ew", padx=6)

        ttk.Label(f, text="Разрешение:").grid(row=1, column=0, sticky="w", pady=3)
        self.scp_res = tk.StringVar(value=s.get("scp_resolution", "1280x720"))
        ttk.Combobox(f, textvariable=self.scp_res, values=scpcb.RESOLUTIONS).grid(
            row=1, column=1, sticky="w", padx=6)
        self.scp_full = tk.BooleanVar(value=s.get("scp_fullscreen", False))
        ttk.Checkbutton(f, text="Полный экран", variable=self.scp_full).grid(row=2, column=1, sticky="w", padx=6)
        self.scp_skip = tk.BooleanVar(value=s.get("scp_skip_launcher", True))
        ttk.Checkbutton(f, text="Без встроенного окна настроек игры",
                        variable=self.scp_skip).grid(row=3, column=1, sticky="w", padx=6)

        buttons = ttk.Frame(f)
        buttons.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Button(buttons, text="▶  Играть", style="Accent.TButton", command=self._scp_play).pack(side="left", ipadx=20, ipady=4)
        ttk.Button(buttons, text="Скачать игру (235 МБ)", command=self._scp_install).pack(side="left", padx=8)
        ttk.Button(buttons, text="Добавить мод (архив)...", command=self._scp_import).pack(side="left")
        saves = ttk.Frame(f)
        saves.grid(row=5, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(saves, text="Сохранить игру", command=lambda: self._backup_dialog("scp")).pack(side="left")
        ttk.Button(saves, text="Восстановить сохранения", command=lambda: self._restore_dialog("scp")).pack(side="left", padx=8)
        ttk.Button(saves, text="Каталог модов", command=self._scp_catalog).pack(side="left")
        if wine.needs_wine():
            ttk.Label(f, text="На Linux игра запускается через Wine; если его нет, лаунчер "
                              "предложит скачать (без прав администратора).",
                      foreground="#aebed2", wraplength=680).grid(row=6, column=0, columnspan=2, sticky="w", pady=(10, 0))
            wb = ttk.Frame(f)
            wb.grid(row=7, column=0, columnspan=2, sticky="w", pady=(6, 0))
            ttk.Button(wb, text="Закрыть зависшую игру", command=self._wine_kill).pack(side="left")
            ttk.Button(wb, text="Обновить Wine", command=self._wine_update).pack(side="left", padx=8)
            ttk.Button(wb, text="Сбросить настройки Wine", command=self._wine_reset).pack(side="left")

    def _scp_catalog(self) -> None:
        tk, ttk = self.tk, self.ttk
        win = tk.Toplevel(self.root)
        win.title("Каталог модов SCP: Containment Breach")
        win.geometry("760x580")
        win.configure(background="#111722")
        frame = ttk.Frame(win, padding=18)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="МОДЫ SCP:CB", style="Brand.TLabel").pack(anchor="w")
        ttk.Label(frame, text="Моды из каталога ModDB. Выберите карточку, чтобы узнать больше.",
                  style="Subtitle.TLabel", wraplength=600).pack(anchor="w", pady=(6, 12))

        def open_mod(hit):
            details = tk.Toplevel(win)
            details.title(hit["title"])
            details.geometry("580x400")
            details.configure(background="#111722")
            panel = ttk.Frame(details, padding=20)
            panel.pack(fill="both", expand=True)
            ttk.Label(panel, text=hit["title"], style="Brand.TLabel", wraplength=520).pack(anchor="w")
            ttk.Label(panel, text=hit.get("description") or "Описание доступно на странице мода.",
                      wraplength=520, justify="left").pack(anchor="w", pady=16)
            def open_site():
                import webbrowser
                webbrowser.open(hit["url"])
            ttk.Button(panel, text="Открыть мод на ModDB", command=open_site).pack(anchor="w")
            ttk.Label(panel, text="Автоматическая установка поддерживает ZIP с полной игрой. Патчи и установщики могут требовать ручной установки.",
                      style="Subtitle.TLabel", wraplength=520).pack(anchor="w", pady=10)
            def choose_file():
                chooser = tk.Toplevel(details)
                chooser.title("Файлы мода")
                chooser.geometry("650x380")
                chooser.configure(background="#111722")
                content = ttk.Frame(chooser, padding=16)
                content.pack(fill="both", expand=True)
                status = tk.StringVar(value="Загрузка списка файлов ModDB...")
                ttk.Label(content, textvariable=status, style="Subtitle.TLabel").pack(anchor="w", pady=(0, 8))
                listing = tk.Listbox(content, background="#1a2433", foreground="#edf3fc",
                                     selectbackground="#3c705f", relief="flat", font=("TkDefaultFont", 10))
                listing.pack(fill="both", expand=True)
                state = {"files": []}
                def display(files):
                    if not chooser.winfo_exists():
                        return
                    state["files"] = files
                    for file in files:
                        listing.insert("end", file["title"])
                    status.set("Выберите полный ZIP с игрой" if files else "Файлы не найдены")
                def load():
                    try:
                        self.call(display, moddb.files(hit["url"]))
                    except LauncherError as e:
                        self.call(status.set, str(e))
                def install_file():
                    selected = listing.curselection()
                    if not selected:
                        status.set("Выберите файл из списка")
                        return
                    file = state["files"][selected[0]]
                    from tkinter import messagebox
                    if not messagebox.askyesno("Установка мода", f"Скачать «{file['title']}» с ModDB и установить отдельно?\n\nВыбирайте полную версию в ZIP, а не патч. Закройте игру перед запуском мода.", parent=chooser):
                        return
                    def task():
                        inst = moddb.install(file["url"], self.layout,
                            progress=lambda b, t, f, tf: self.progress("ModDB", b, t, f, tf), log=self.log)
                        self.call(self._fill_scp)
                        self.call(self.scp_instance.set, inst.name)
                        self.call(messagebox.showinfo, "Мод установлен", f"Создана отдельная копия: {inst.name}")
                    self.run_task(task, "Скачивание и установка мода с ModDB...")
                ttk.Button(content, text="Скачать и установить", style="Accent.TButton", command=install_file).pack(anchor="w", pady=8)
                threading.Thread(target=load, daemon=True).start()
            ttk.Button(panel, text="Выбрать файл и установить", style="Accent.TButton", command=choose_file).pack(anchor="w")
            if hit.get("url", "").rstrip("/").endswith("/scp-containment-breach-ultimate-edition"):
                ttk.Button(panel, text="Установить проверенную версию", style="Accent.TButton",
                           command=lambda: install_selected(scpcb.CATALOG_MODS[0])).pack(anchor="w")

        cards = Cards(frame, self, open_mod)
        status = tk.StringVar(value="Загрузка каталога ModDB...")
        ttk.Label(frame, textvariable=status, style="Subtitle.TLabel", wraplength=650).pack(anchor="w", pady=8)

        def install_selected(item):
            from tkinter import messagebox
            if not messagebox.askyesno("Установка мода", f"Скачать {item['name']} ({item['size'] // 2**20} МБ) и установить как отдельную игру?", parent=win):
                return
            def task():
                inst = scpcb.install_catalog_mod(self.layout, item,
                    progress=lambda b, t, f, tf: self.progress("Мод SCP:CB", b, t, f, tf), log=self.log)
                self.call(self._fill_scp)
                self.call(self.scp_instance.set, inst.name)
                self.call(messagebox.showinfo, "Мод установлен", f"Установлена копия: {inst.name}")
            self.run_task(task, "Установка мода SCP:CB...")

        def display(hits):
            if win.winfo_exists():
                cards.show(hits)
                status.set(f"Модов на странице: {len(hits)} · источник: ModDB")

        def load():
            try:
                self.call(display, moddb.browse())
            except LauncherError as e:
                self.call(status.set, str(e))
        threading.Thread(target=load, daemon=True).start()

    def _wine_kill(self) -> None:
        def task() -> None:
            done = wine.kill(wine.resolve(self.layout), self.layout.wine_prefix)
            self.log("Программы Wine закрыты" if done else "Запущенных программ Wine нет")
        self.run_task(task, "Закрываю программы Wine...")

    def _wine_update(self) -> None:
        def task() -> None:
            wine.install(self.layout, progress=lambda b, t, f, tf: self.progress("Wine", b, t, f, tf),
                         log=self.log)
        self.run_task(task, "Проверка обновлений Wine...")

    def _wine_reset(self) -> None:
        from tkinter import messagebox
        if not messagebox.askyesno("Wine", "Сбросить папку настроек Wine? Это помогает, если игра "
                                           "перестала запускаться. Сохранения не пострадают."):
            return

        def task() -> None:
            self.log("Папка настроек Wine удалена, при запуске создастся заново"
                     if wine.reset_prefix(self.layout) else "Папки настроек Wine ещё нет")
        self.run_task(task, "Сброс настроек Wine...")

    def _fill_scp(self) -> None:
        names = [i.name for i in scpcb.list_instances(self.layout)]
        self.scp_box["values"] = names
        if self.scp_instance.get() not in names:
            self.scp_instance.set(names[0] if names else "")

    def _scp_install(self) -> None:
        def task() -> None:
            inst = scpcb.install(self.layout, "latest", force=False,
                                 progress=lambda b, t, f, tf: self.progress("SCP:CB", b, t, f, tf),
                                 log=self.log)
            self.call(self._fill_scp)
            self.call(self.scp_instance.set, inst.name)
        self.run_task(task, "Скачивание SCP:CB...")

    def _scp_import(self) -> None:
        from tkinter import filedialog, simpledialog
        path = filedialog.askopenfilename(
            title="Архив с модом SCP:CB",
            filetypes=[("Архивы", "*.zip *.7z *.rar *.tar.gz *.tar.xz"), ("Все файлы", "*")])
        if not path:
            return
        name = simpledialog.askstring("Имя копии", "Короткое имя (латиница, без пробелов):",
                                      parent=self.root)
        if not name:
            return

        def task() -> None:
            inst = scpcb.import_path(self.layout, Path(path), name.strip(), log=self.log)
            self.call(self._fill_scp)
            self.call(self.scp_instance.set, inst.name)
        self.run_task(task, "Импорт мода...")

    def _scp_play(self) -> None:
        self._save_settings()
        if not self.scp_instance.get():
            from tkinter import messagebox
            if messagebox.askyesno("SCP:CB", "Игра ещё не скачана. Скачать сейчас (235 МБ)?"):
                self._scp_install()
            return
        need_wine = False
        if wine.needs_wine():
            try:
                wine.find_wine(self.layout)
            except LauncherError:
                from tkinter import messagebox
                if not messagebox.askyesno("Wine", "Для SCP:CB на Linux нужен Wine. Скачать "
                                                   "переносной Wine (~95 МБ, без прав администратора)?"):
                    return
                need_wine = True
        try:
            w, h = (int(x) for x in self.scp_res.get().lower().split("x"))
            resolution = (w, h)
        except ValueError:
            resolution = None
        name = self.scp_instance.get()
        fullscreen, skip = bool(self.scp_full.get()), bool(self.scp_skip.get())
        with self.scp_diagnostic_lock:
            self.scp_diagnostic.clear()
            self.scp_diagnostic.append(f"Запуск SCP:CB: {name}")

        def task() -> None:
            if need_wine:
                wine.install(self.layout, progress=lambda b, t, f, tf: self.progress("Wine", b, t, f, tf),
                             log=self.log)
            inst = scpcb.get_instance(self.layout, name)
            self.log(f"Запуск SCP:CB '{inst.name}'")
            proc = scpcb.start(self.layout, inst, resolution=resolution, fullscreen=fullscreen,
                               skip_launcher=skip, log=self.log, popen_kwargs=self._popen_kwargs())
            self._watch(proc, "SCP:CB")
        self.run_task(task, "Запуск SCP:CB...")

    # ------------------------------------------------------------ проверка ПК

    def _build_doctor(self) -> None:
        tk, ttk, f = self.tk, self.ttk, self.doc_tab
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Button(row, text="Создать диагностику", style="Accent.TButton", command=self._doctor).pack(side="left")
        ttk.Button(row, text="Скопировать текст", command=self._copy_report).pack(side="left", padx=8)
        ttk.Button(row, text="Сохранить в файл", command=self._save_report).pack(side="left")
        ttk.Label(f, text="Попробуйте запустить SCP:CB, затем создайте отчёт и отправьте его текстом.",
                  wraplength=670).pack(anchor="w", pady=(8, 0))
        self.doc_text = tk.Text(f, height=8, wrap="word", state="disabled",
                                background="#253247", foreground="#edf3fc", relief="flat",
                                padx=10, pady=8, font=("TkFixedFont", 10))
        self.doc_text.pack(fill="both", expand=True, pady=(6, 0))

    def _doctor(self) -> None:
        with self.scp_diagnostic_lock:
            recent = "\n".join(self.scp_diagnostic)
        def task() -> None:
            text = doctor.report(self.layout, recent)
            self.call(self._show_doctor, text)
        self.run_task(task, "Проверка компьютера...")

    def _copy_report(self) -> None:
        from tkinter import messagebox
        if not self.diagnostic_report:
            messagebox.showinfo("Диагностика", "Сначала нажмите «Создать диагностику».", parent=self.root)
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self.diagnostic_report)
        self.status.set("Отчёт скопирован")

    def _save_report(self) -> None:
        from tkinter import filedialog, messagebox
        if not self.diagnostic_report:
            messagebox.showinfo("Диагностика", "Сначала нажмите «Создать диагностику».", parent=self.root)
            return
        path = filedialog.asksaveasfilename(parent=self.root, title="Сохранить диагностику",
                                            initialfile="techlauncher-diagnostics.txt", defaultextension=".txt",
                                            filetypes=[("Текстовый файл", "*.txt")])
        if path:
            try:
                Path(path).write_text(self.diagnostic_report, encoding="utf-8")
                self.status.set("Отчёт сохранён")
            except OSError as e:
                messagebox.showerror("Диагностика", f"Не удалось сохранить отчёт: {e}", parent=self.root)

    def _show_doctor(self, text: str) -> None:
        self.diagnostic_report = text
        t = self.doc_text
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", text)
        t.configure(state="disabled")

    # ------------------------------------------------------------ перенос через облако

    def _build_transfer(self) -> None:
        ttk, frame = self.ttk, self.transfer_tab
        ttk.Label(frame, text="ПЕРЕНОС МЕЖДУ КОМПЬЮТЕРАМИ",
                  style="Card.TLabel", font=("TkDefaultFont", 12, "bold")).pack(anchor="w")
        server = ttk.Frame(frame)
        server.pack(fill="x", pady=(10, 0))
        ttk.Label(server, text="Личный сервер:").pack(side="left")
        self.personal_url = self.tk.StringVar(value=self.settings.get("personal_server_url", "http://127.0.0.1:3055"))
        ttk.Entry(server, textvariable=self.personal_url).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(server, text="Вставить", command=self._paste_personal_url).pack(side="left", padx=(0, 8))
        ttk.Button(server, text="Войти", command=self._personal_login).pack(side="left")
        ttk.Button(server, text="Выйти", command=self._personal_logout).pack(side="left", padx=(8, 0))
        self.personal_status = self.tk.StringVar(value="Не подключено")
        ttk.Label(frame, textvariable=self.personal_status).pack(anchor="w", pady=(4, 0))
        choices = ttk.Frame(frame)
        choices.pack(anchor="w", pady=(4, 0))
        self.personal_mode = self.tk.StringVar(value="quick")
        ttk.Radiobutton(choices, text="Быстро: сохранения и настройки", variable=self.personal_mode,
                        value="quick").pack(side="left")
        ttk.Radiobutton(choices, text="Полный архив", variable=self.personal_mode,
                        value="full").pack(side="left", padx=(14, 0))
        buttons = ttk.Frame(frame)
        buttons.pack(anchor="w", pady=(8, 0))
        ttk.Button(buttons, text="Сохранить на сервер", style="Accent.TButton", command=self._personal_save).pack(side="left")
        ttk.Button(buttons, text="Загрузить с сервера", command=self._personal_restore).pack(side="left", padx=8)
        ttk.Label(frame, text="Копии хранятся отдельно. Для быстрой копии установите ту же копию SCP на другом ПК. "
                              "Перед переносом закройте игры.", justify="left", wraplength=670).pack(anchor="w", pady=(8, 0))
        videos = ttk.Frame(frame)
        videos.pack(anchor="w", pady=(8, 0))
        ttk.Button(videos, text="Папка записей OBS", command=self._video_choose_folder).pack(side="left")
        ttk.Button(videos, text="Видео на сервере", command=self._videos_list).pack(side="left", padx=8)
        self.video_folder = self.tk.StringVar(value=self.settings.get("video_folder", ""))
        ttk.Label(frame, textvariable=self.video_folder, wraplength=670).pack(anchor="w")
        ttk.Label(frame, text="После входа законченные видео из папки отправляются автоматически, пока открыт лаунчер.",
                  wraplength=670).pack(anchor="w")
        ttk.Label(frame, text="ИЛИ АРХИВ ЧЕРЕЗ ЯНДЕКС ДИСК", font=("TkDefaultFont", 9, "bold")).pack(anchor="w", pady=(10, 4))
        actions = ttk.Frame(frame)
        actions.pack(anchor="w")
        ttk.Button(actions, text="Создать архив", style="Accent.TButton", command=self._transfer_export).pack(side="left")
        ttk.Button(actions, text="Открыть Яндекс Диск", command=self._open_yandex_disk).pack(side="left", padx=8)
        ttk.Button(actions, text="Восстановить архив", command=self._transfer_import).pack(side="left")
        ttk.Label(frame, text="Архив может быть большим. Аккаунты Microsoft и Wine не включаются.",
                  justify="left", wraplength=670).pack(anchor="w", pady=(8, 0))

    def _paste_personal_url(self) -> None:
        from tkinter import messagebox
        try:
            value = self.root.clipboard_get().strip()
        except self.tk.TclError:
            value = ""
        if not value:
            messagebox.showinfo("Личный сервер", "Скопируйте адрес сервера и нажмите «Вставить» ещё раз.", parent=self.root)
            return
        self.personal_url.set(value)

    def _personal_login(self) -> None:
        from tkinter import simpledialog
        url = self.personal_url.get().strip()
        try:
            client = personal_sync.Client(url)
        except LauncherError as e:
            from tkinter import messagebox
            messagebox.showerror("Личный сервер", str(e), parent=self.root)
            return
        username = simpledialog.askstring("Личный сервер", "Личный логин:", parent=self.root)
        if not username:
            return
        password = simpledialog.askstring("Личный сервер", "Пароль:", show="*", parent=self.root)
        if password is None:
            return
        def finish():
            self.personal_client = client
            self.settings.set("personal_server_url", url)
            self.settings.save()
            self.personal_status.set("Подключено к личному серверу")
            self._video_start()
        def task():
            client.login(username, password)
            self.call(finish)
        self.run_task(task, "Вход на личный сервер...")

    def _personal_logout(self) -> None:
        if self.video_stop is not None:
            self.video_stop.set()
            self.video_stop = None
        client = self.personal_client
        self.personal_client = None
        self.personal_status.set("Не подключено")
        if client is not None:
            def task():
                client.logout()
                self.log("Сессия личного сервера закрыта")
            self.run_task(task, "Выход с личного сервера...")

    def _video_choose_folder(self) -> None:
        from tkinter import filedialog
        folder = filedialog.askdirectory(parent=self.root, title="Выберите папку записи OBS")
        if not folder:
            return
        self.video_folder.set(folder)
        self.settings.set("video_folder", folder)
        self.settings.save()
        self._video_start()

    def _video_start(self) -> None:
        if self.video_stop is not None:
            self.video_stop.set()
            self.video_stop = None
        folder = self.video_folder.get()
        if not folder or self.personal_client is None:
            return
        if not sys.platform.startswith("linux"):
            self.log("Автоотправка видео пока доступна только на Linux")
            return
        stop = threading.Event()
        self.video_stop = stop
        server_id = hashlib.sha256(self.personal_url.get().strip().encode("utf-8")).hexdigest()[:16]
        state = self.layout.main_dir / ("personal-video-uploads-" + server_id + ".json")
        threading.Thread(target=video_watch.watch, args=(folder, self.personal_client, stop, self.log, state), daemon=True).start()

    def _videos_list(self) -> None:
        from tkinter import messagebox, filedialog
        client = self.personal_client
        if client is None:
            messagebox.showinfo("Видео", "Сначала войдите на личный сервер.", parent=self.root)
            return
        def display(items):
            window = self.tk.Toplevel(self.root)
            window.title("Видео на личном сервере")
            window.geometry("600x350")
            listing = self.tk.Listbox(window)
            listing.pack(fill="both", expand=True, padx=10, pady=10)
            for item in items:
                listing.insert("end", f"{item['name']} — {_fmt(item['size'])}")
            def download():
                selected = listing.curselection()
                if not selected:
                    return
                item = items[selected[0]]
                path = filedialog.asksaveasfilename(parent=window, title="Сохранить видео", initialfile=item["name"])
                if not path:
                    return
                def task():
                    client.download_video(item, Path(path))
                    self.call(messagebox.showinfo, "Видео", "Видео скачано.")
                self.run_task(task, "Скачивание видео...")
            self.ttk.Button(window, text="Скачать", command=download).pack(pady=(0, 10))
        def task():
            self.call(display, client.list_videos())
        self.run_task(task, "Получение списка видео...")

    def _personal_save(self) -> None:
        from tkinter import messagebox
        client = self.personal_client
        if client is None:
            messagebox.showinfo("Личный сервер", "Сначала войдите на личный сервер.", parent=self.root)
            return
        self._save_settings()
        mode = self.personal_mode.get()
        def task():
            personal_sync.save(client, self.layout, mode)
            label = "Быстрая копия сохранена" if mode == "quick" else "Полный архив сохранён"
            self.call(messagebox.showinfo, "Сохранено", f"{label} на личном сервере.")
        self.run_task(task, "Создание и отправка копии на сервер...")

    def _personal_restore(self) -> None:
        from tkinter import messagebox
        client = self.personal_client
        if client is None:
            messagebox.showinfo("Личный сервер", "Сначала войдите на личный сервер.", parent=self.root)
            return
        mode = self.personal_mode.get()
        if not messagebox.askyesno("Загрузка с сервера", "Закройте игры. Данные из выбранной копии заменят соответствующие текущие; прежние папки сохранятся рядом. После загрузки перезапустите лаунчер. Продолжить?", parent=self.root):
            return
        def finish():
            self.transfer_restored = True
            messagebox.showinfo("Копия загружена", "Данные восстановлены. Перезапустите лаунчер.", parent=self.root)
        def task():
            personal_sync.restore(client, self.layout, mode)
            self.call(finish)
        self.run_task(task, "Загрузка копии с личного сервера...")

    @staticmethod
    def _open_yandex_disk() -> None:
        import webbrowser
        webbrowser.open("https://disk.yandex.ru/client/disk")

    def _transfer_export(self) -> None:
        from tkinter import filedialog, messagebox
        path = filedialog.asksaveasfilename(parent=self.root, title="Создать архив для Яндекс Диска",
                                            initialfile="techlauncher-data.zip", defaultextension=".zip",
                                            filetypes=[("Архив ZIP", "*.zip")])
        if not path:
            return
        self._save_settings()
        def finish():
            self.log(f"Архив создан: {path}")
            if messagebox.askyesno("Архив готов", f"Архив создан:\n{path}\n\nОткрыть Яндекс Диск? Затем загрузите туда этот файл.", parent=self.root):
                self._open_yandex_disk()
        def task():
            backups.create_transfer(self.layout, Path(path))
            self.call(finish)
        self.run_task(task, "Создание архива для переноса...")

    def _transfer_import(self) -> None:
        from tkinter import filedialog, messagebox
        path = filedialog.askopenfilename(parent=self.root, title="Выберите скачанный архив TechLauncher",
                                          filetypes=[("Архив ZIP", "*.zip")])
        if not path:
            return
        if not messagebox.askyesno("Восстановление данных", "Закройте Minecraft и SCP:CB. Данные из архива заменят текущие, а прежние папки будут сохранены рядом. После восстановления перезапустите лаунчер. Продолжить?", parent=self.root):
            return
        def finish(previous):
            self.transfer_restored = True
            self.log("Данные восстановлены. Перезапустите лаунчер.")
            messagebox.showinfo("Данные восстановлены", "Перезапустите лаунчер. Прежние данные сохранены в папках с окончанием .before-...", parent=self.root)
        def task():
            previous = backups.restore_transfer(self.layout, Path(path))
            self.call(finish, previous)
        self.run_task(task, "Восстановление данных...")
