"""Карточки каталога; загрузка изображений не блокирует окно."""

import io
import threading
from urllib.parse import urlparse
from urllib.request import Request, urlopen


class Cards:
    def __init__(self, parent, app, on_open):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.app, self.on_open = tk, app, on_open
        self.container = ttk.Frame(parent)
        self.container.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(self.container, background="#111722", highlightthickness=0)
        scroll = ttk.Scrollbar(self.container, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.grid = tk.Frame(self.canvas, background="#111722")
        self.window = self.canvas.create_window((0, 0), window=self.grid, anchor="nw")
        self.grid.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self.window, width=e.width))
        self.canvas.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-int(e.delta / 120), "units"))
        self.canvas.bind("<Button-4>", lambda e: self.canvas.yview_scroll(-1, "units"))
        self.canvas.bind("<Button-5>", lambda e: self.canvas.yview_scroll(1, "units"))
        self.generation = 0

    def show(self, items):
        self.generation += 1
        generation = self.generation
        for child in self.grid.winfo_children():
            child.destroy()
        for col in range(3):
            self.grid.grid_columnconfigure(col, weight=1, uniform="card")
        for index, item in enumerate(items):
            box = self.tk.Frame(self.grid, background="#1a2433", padx=10, pady=10, cursor="hand2")
            box.grid(row=index // 3, column=index % 3, sticky="nsew", padx=4, pady=4)
            box.configure(takefocus=True)
            box.bind("<Return>", lambda e, current=item: self.on_open(current))
            icon = self.tk.Label(box, text="◆", width=12, height=5, background="#253a49", foreground="#58c99a")
            icon.pack(pady=(0, 8))
            name = self.tk.Label(box, text=item.get("title", ""), background="#1a2433", foreground="#edf3fc",
                                 font=("TkDefaultFont", 10, "bold"), wraplength=190, justify="center")
            name.pack()
            author = self.tk.Label(box, text=item.get("author", "ModDB"), background="#1a2433", foreground="#aebed2",
                                   wraplength=190, justify="center")
            author.pack(pady=(3, 0))
            for w in (box, icon, name, author):
                w.bind("<Button-1>", lambda e, current=item: self.on_open(current))
            url = item.get("icon_url", "")
            if url:
                threading.Thread(target=self._load, args=(url, icon, generation), daemon=True).start()

    def _load(self, url, label, generation):
        try:
            parsed = urlparse(url)
            if parsed.scheme != "https" or parsed.hostname not in ("cdn.modrinth.com", "media.moddb.com", "dl.flathub.org"):
                return
            req = Request(url, headers={"User-Agent": "TechLauncher/0.1 (https://github.com/AxxRipz2016/techlauncher)"})
            with urlopen(req, timeout=12) as response:
                if urlparse(response.geturl()).hostname not in ("cdn.modrinth.com", "media.moddb.com", "dl.flathub.org"):
                    return
                data = response.read(2 * 1024 * 1024 + 1)
            if len(data) > 2 * 1024 * 1024:
                return
            try:
                from PIL import Image, ImageDraw
                img = Image.open(io.BytesIO(data)).convert("RGBA")
                img.thumbnail((96, 96))
                canvas = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
                canvas.paste(img, ((96 - img.width) // 2, (96 - img.height) // 2))
                mask = Image.new("L", (96, 96), 0)
                ImageDraw.Draw(mask).rounded_rectangle((0, 0, 95, 95), radius=18, fill=255)
                canvas.putalpha(mask)
                out = io.BytesIO()
                canvas.save(out, format="PNG")
                data = out.getvalue()
            except ImportError:
                pass
            self.app.call(self._display, label, data, generation)
        except Exception:
            return

    def _display(self, label, data, generation):
        if generation != self.generation or not label.winfo_exists():
            return
        import base64
        try:
            photo = self.tk.PhotoImage(data=base64.b64encode(data))
            if photo.width() > 96 or photo.height() > 96:
                factor = max(1, (max(photo.width(), photo.height()) + 95) // 96)
                photo = photo.subsample(factor, factor)
            label.configure(image=photo, text="", width=96, height=96)
            label.image = photo
        except self.tk.TclError:
            pass
