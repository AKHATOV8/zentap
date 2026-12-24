"""Приложение ZenTap для Mac и Windows: показывает ID и пароль этого компьютера
и подключается к другим компьютерам. Запуск: python app.py"""
import ipaddress
import asyncio
import io
import json
import math
import os
import plistlib
import queue
import socket
import subprocess
from pathlib import Path
import sys
import webbrowser
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
import traceback
from tkinter import filedialog, messagebox

from PIL import Image, ImageDraw, ImageTk

import update
import viewer
import zentap

MAC = zentap.MAC
ICONS = Path(__file__).parent / "icons"
# Оформление — тема Violet (тёмная) с ui.shadcn.com: цвета из её файла тем, размеры сняты со страниц компонентов
INK, SURFACE, RAISED, LINE = "#030712", "#0B1120", "#1F2937", "#1F2937"
TEXT, CARD, FULL = "#E5E7EB", 388, 792  # CARD — ширина карточки, FULL — карточки во всю ширину раздела
ACCENT, HOVER, PRESSED, INDIGO, MUTED, WARN = "#6D28D9", "#7C3AED", "#5B21B6", "#A78BFA", "#9CA3AF", "#FF9F0A"
RING, DARK, FIELD = "#8B5CF6", "#030712", "#070D1A"  # кольцо фокуса; текст на светлой заливке; фон полей ввода
FONT = ".AppleSystemUIFont" if MAC else "Segoe UI"
BAD, MINT, GOOD, ROSE = "#FF453A", "#34D399", "#1FA97A", "#F87171"  # ошибка, «на связи», заливка кнопки при успехе


def mix(start, end, t):
    """Цвет между двумя цветами вида #RRGGBB: t = 0 — первый, 1 — второй."""
    a, b = (tuple(int(color[i : i + 2], 16) for i in (1, 3, 5)) for color in (start, end))
    return "#%02x%02x%02x" % tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def animate(widget, ms, step, done=None, key="main"):
    """Плавно ведёт step(t) от 0 до 1 за ms миллисекунд: быстро в начале, мягко в конце.

    Новое движение с тем же key обрывает прежнее, чтобы два эффекта не дёргали одно и то же.
    shortcut: настройку системы «Уменьшить движение» не читаем; учесть, если эффекты кому-то мешают.
    """
    runs = widget.__dict__.setdefault("runs", {})
    mine = runs[key] = runs.get(key, 0) + 1
    start = time.monotonic()

    def tick():
        if not widget.winfo_exists() or runs[key] != mine:
            return
        t = min(1, (time.monotonic() - start) * 1000 / ms)
        step(1 - (1 - t) ** 3)
        if t < 1:
            widget.after(16, tick)
        elif done:
            done()

    tick()


def appear(window):
    """Окно проявляется из прозрачного, а не выскакивает."""
    window.attributes("-alpha", 0)
    window.after(60, lambda: animate(window, 220, lambda t: window.attributes("-alpha", t), key="appear"))


def run_host(port):
    """Режим приёма подключений: отдельный процесс, потому что macOS требует главный поток и для окна, и для мыши."""
    if MAC:  # иначе в Dock появляется вторая иконка ZenTap
        import AppKit

        AppKit.NSApplication.sharedApplication().setActivationPolicy_(AppKit.NSApplicationActivationPolicyProhibited)
    zentap.DATA.mkdir(exist_ok=True)
    # у оконного приложения нет консоли: всё, что пошло не так, остаётся в журнале
    sys.stdout = sys.stderr = open(zentap.DATA / "host.log", "w", encoding="utf-8", buffering=1)
    link = socket.create_connection(("127.0.0.1", port))  # связь с главным окном

    def listen():
        for line in link.makefile("r", encoding="utf-8"):
            order, access = json.loads(line), zentap.access
            if "answer" in order:
                access.loop.call_soon_threadsafe(access.answer, order["answer"], order["ok"])
            elif "kick" in order:  # хозяин отключает устройство (и, если forbid, закрывает ему вход)
                access.loop.call_soon_threadsafe(access.kick, order["kick"], order.get("forbid", False))
            elif "say" in order:  # хозяин пишет в чат всем подключённым
                asyncio.run_coroutine_threadsafe(access.tell({"chat": order["say"]}), access.loop)
        os._exit(0)  # связь оборвалась — окна больше нет, даже если оно упало

    threading.Thread(target=listen, daemon=True).start()
    try:
        asyncio.run(zentap.main(
            lambda request, name: link.sendall((json.dumps({"ask": request, "name": name}) + "\n").encode()),
            lambda guests: link.sendall((json.dumps({"guests": guests}) + "\n").encode()),
            lambda name, text: link.sendall((json.dumps({"chat": text, "from": name}) + "\n").encode()),
        ))
    except BaseException:
        traceback.print_exc()
        raise


def start_host(port):
    command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]
    return subprocess.Popen([*command, "--host", str(port)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def autostart(enable=None):
    """Запуск ZenTap при входе в систему: без аргумента отвечает, включён ли он, иначе включает или выключает."""
    command = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, os.path.abspath(__file__)]
    if MAC:
        agent = Path.home() / "Library/LaunchAgents/com.akhatov.zentap.plist"
        if enable is None:
            return agent.exists()
        if enable:
            agent.parent.mkdir(parents=True, exist_ok=True)
            agent.write_bytes(plistlib.dumps({"Label": "com.akhatov.zentap", "ProgramArguments": command, "RunAtLoad": True}))
        else:
            agent.unlink(missing_ok=True)
        return enable
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0, winreg.KEY_ALL_ACCESS) as key:
        try:
            if enable is None:
                return bool(winreg.QueryValueEx(key, "ZenTap"))
            if enable:
                winreg.SetValueEx(key, "ZenTap", 0, winreg.REG_SZ, subprocess.list2cmdline(command))
            else:
                winreg.DeleteValue(key, "ZenTap")
        except FileNotFoundError:
            return False
    return enable


_shapes = {}  # готовые сглаженные фигуры для Windows


def rounded(canvas, x1, y1, x2, y2, radius, fill, outline=None, width=1, tags=(), back=None):
    """Скруглённый прямоугольник. back — цвет под фигурой, если это не фон самого холста."""
    if not MAC:  # Windows фигуры Tk не сглаживает («лесенка» на углах): рисуем вчетверо крупнее и уменьшаем
        w, h = round(x2 - x1), round(y2 - y1)
        if w < 2 or h < 2:
            return
        key = (w, h, radius, fill, outline, width, back or canvas["bg"])
        if key not in _shapes:
            if len(_shapes) > 400:
                _shapes.clear()
            big = Image.new("RGB", (w * 4, h * 4), key[-1])
            draw = ImageDraw.Draw(big)
            draw.rounded_rectangle((0, 0, w * 4 - 1, h * 4 - 1), radius * 4, fill=outline or fill)
            if outline and outline != fill:
                draw.rounded_rectangle((width * 4, width * 4, (w - width) * 4 - 1, (h - width) * 4 - 1), (radius - width) * 4, fill=fill)
            _shapes[key] = ImageTk.PhotoImage(big.resize((w, h), Image.LANCZOS))
        canvas.shapes = getattr(canvas, "shapes", [])[-8:] + [_shapes[key]]  # ссылки хранятся, иначе Tk сотрёт картинку
        canvas.create_image(round(x1), round(y1), image=_shapes[key], anchor="nw", tags=tags)
        return
    # На Mac — из кругов и прямоугольников: их Tk сглаживает сам, и на Retina они остаются чёткими
    if outline and outline != fill:  # обводка — та же фигура чуть крупнее, под заливкой
        rounded(canvas, x1, y1, x2, y2, radius, outline, tags=tags)
        x1, y1, x2, y2, radius = x1 + width, y1 + width, x2 - width, y2 - width, radius - width
    d = 2 * radius
    for x, y in ((x1, y1), (x2 - d, y1), (x1, y2 - d), (x2 - d, y2 - d)):
        canvas.create_oval(x, y, x + d, y + d, fill=fill, outline="", tags=tags)
    canvas.create_rectangle(x1 + radius, y1, x2 - radius, y2, fill=fill, outline="", tags=tags)
    canvas.create_rectangle(x1, y1 + radius, x2, y2 - radius, fill=fill, outline="", tags=tags)


class Panel(tk.Canvas):
    """Скруглённая подложка, которая растёт по содержимому; содержимое кладут в .body."""

    def __init__(self, parent, fill, radius, pad, outline, width=1):
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, height=1, width=width)
        self.fill, self.radius, self.pad, self.outline, self.drawn = fill, radius, pad, outline, None
        self.body = tk.Frame(self, bg=fill)
        self.item = self.create_window(pad, pad, window=self.body, anchor="nw")
        self.body.bind("<Configure>", self.fit)
        self.bind("<Configure>", self.fit)

    def fit(self, event=None):
        width, height = self.winfo_width(), self.body.winfo_reqheight() + 2 * self.pad
        if (width, height, self.outline) == self.drawn:
            return
        self.drawn = (width, height, self.outline)
        self.itemconfigure(self.item, width=width - 2 * self.pad)
        self.configure(height=height)
        self.delete("back")
        rounded(self, 0, 0, width, height, self.radius, self.fill, self.outline, tags="back")
        self.tag_lower("back")

    def outline_with(self, color):
        self.outline = color
        self.fit()

    def glow(self, color, ms=180):
        """Обводка плавно перетекает в новый цвет и запоминает его как спокойный."""
        start, self.rest = self.outline, color
        animate(self, ms, lambda t: self.outline_with(mix(start, color, t)))

    def flash(self, color, ms=700):
        """Обводка вспыхивает цветом и возвращается к спокойной."""
        rest = getattr(self, "rest", self.outline)
        animate(self, ms, lambda t: self.outline_with(mix(color, rest, t)))

    def shake(self):
        """Ошибка: содержимое вздрагивает, обводка вспыхивает красным."""
        self.flash(BAD)
        animate(self, 450, lambda t: self.coords(self.item, self.pad + 7 * math.sin(t * 5 * math.pi) * (1 - t), self.pad), key="shake")


class Button(tk.Canvas):
    """Кнопка: работает от мыши и с клавиатуры (Tab, затем пробел или Enter). quiet — второстепенная."""

    def __init__(self, parent, text, action, quiet=False, width=None, danger=False):
        self.height, self.colors = (32, (RAISED, "#2A3649", "#172033")) if quiet else (40, (ACCENT, HOVER, PRESSED))
        self.danger = danger
        if danger:  # опасное действие: красный текст, заливка появляется только под мышью
            self.colors = (parent["bg"], mix(parent["bg"], ROSE, 0.14), mix(parent["bg"], ROSE, 0.24))
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, height=self.height, cursor="hand2", takefocus=1)
        if width:
            self.configure(width=width)
        self.text, self.action, self.quiet, self.color, self.inset = text, action, quiet, self.colors[0], 0
        self.radius = 10  # 16 при ширине 32 — круглая кнопка
        for event, index in (("<Enter>", 1), ("<Leave>", 0), ("<ButtonPress-1>", 2)):
            self.bind(event, lambda e, index=index: self.fade(self.colors[index], 2 if index == 2 else 0))
        self.bind("<ButtonRelease-1>", lambda e: (self.fade(self.colors[1]), action()))
        for key in ("<Return>", "<space>"):
            self.bind(key, lambda e: action())
        for event in ("<Configure>", "<FocusIn>", "<FocusOut>"):
            self.bind(event, lambda e: self.after_idle(self.paint))

    def paint(self, color=None):
        if not self.winfo_exists():
            return
        self.color = color or self.color
        self.delete("all")
        focused = self.focus_get() is self
        inset = self.inset  # нажатая кнопка чуть сжимается
        rounded(self, inset, inset, self.winfo_width() - inset, self.height - inset, min(self.radius, self.height / 2 - inset), self.color, RING if focused else LINE if self.quiet and not self.danger else None, 2 if focused else 1)
        light = sum(int(self.color[i:i + 2], 16) for i in (1, 3, 5)) > 420  # на светлой заливке текст тёмный
        font = (FONT, 13) if self.quiet else (FONT, 13, "bold")
        self.create_text(self.winfo_width() / 2, self.height / 2, text=self.text, fill=ROSE if self.danger else DARK if light else "#FAFAFA", font=font)

    def fade(self, color, inset=0):
        """Плавно меняет цвет кнопки; inset — на сколько точек она сжата."""
        start, self.inset = self.color, inset
        animate(self, 130, lambda t: self.paint(mix(start, color, t)))

    def label(self, text):
        if text != self.text:
            self.text = text
            self.paint()


class Switch(tk.Canvas):
    """Переключатель из нескольких положений; changed(номер) вызывается при смене. Клавиши: Tab, затем стрелки."""

    def __init__(self, parent, labels, selected, changed, segment=96):
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, width=segment * len(labels) + 4, height=32, cursor="hand2", takefocus=1)
        self.labels, self.selected, self.changed, self.segment, self.at = labels, selected, changed, segment, selected  # at — где сейчас ползунок
        self.bind("<Button-1>", lambda e: self.choose(min(len(labels) - 1, max(0, (e.x - 2) // segment))))
        self.bind("<Left>", lambda e: self.choose(max(0, self.selected - 1)))
        self.bind("<Right>", lambda e: self.choose(min(len(labels) - 1, self.selected + 1)))
        for event in ("<FocusIn>", "<FocusOut>"):
            self.bind(event, lambda e: self.after_idle(self.paint))
        self.paint()

    def choose(self, index):
        if index != self.selected:
            start, self.selected = self.at, index
            animate(self, 200, lambda t: (setattr(self, "at", start + (index - start) * t), self.paint()))
            self.changed(index)

    def paint(self):
        if not self.winfo_exists():
            return
        self.delete("all")
        step = self.segment
        rounded(self, 0, 0, step * len(self.labels) + 4, 32, 10, RAISED, RING if self.focus_get() is self else None)
        rounded(self, 3 + step * self.at, 3, 1 + step * (self.at + 1), 29, 8, INK, "#374151", back=RAISED)
        for index, label in enumerate(self.labels):
            active = index == self.selected
            self.create_text(2 + step * (index + 0.5), 16, text=label, fill="#FAFAFA" if active else MUTED, font=(FONT, 12, "bold" if active else "normal"))


class Toggle(tk.Canvas):
    """Выключатель-ползунок, как Switch в shadcn/ui; changed(включено) вызывается при смене. Клавиши: Tab, затем пробел."""

    def __init__(self, parent, on, changed):
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, width=44, height=26, cursor="hand2", takefocus=1)
        self.on, self.changed, self.at = bool(on), changed, float(bool(on))  # at — где сейчас кружок, от 0 до 1
        for event in ("<Button-1>", "<space>", "<Return>"):
            self.bind(event, lambda e: self.flip())
        for event in ("<FocusIn>", "<FocusOut>"):
            self.bind(event, lambda e: self.after_idle(self.paint))
        self.paint()

    def flip(self):
        start, self.on = self.at, not self.on
        animate(self, 160, lambda t: (setattr(self, "at", start + (self.on - start) * t), self.paint()))
        self.changed(self.on)

    def paint(self):
        if not self.winfo_exists():
            return
        self.delete("all")
        track = mix("#374151", ACCENT, self.at)
        if self.focus_get() is self:
            rounded(self, 0, 0, 44, 26, 13, self["bg"], RING, 2)
        rounded(self, 3, 3, 41, 23, 10, track)
        x = 5 + 18 * self.at
        rounded(self, x, 5, x + 16, 21, 8, "#F9FAFB", back=track)


def draw_logo(canvas, x0, y0, size):
    """Рисует знак ZenTap на холсте. На Mac — линиями (чётко на Retina); Windows линии не сглаживает, там картинка."""
    if not MAC:
        canvas.logo = ImageTk.PhotoImage(Image.open(ICONS / "logo.png").resize((size, size), Image.LANCZOS))  # ссылка хранится, иначе Tk сотрёт картинку
        canvas.create_image(x0, y0, image=canvas.logo, anchor="nw")
        return
    cx, cy, radius, width = x0 + size / 2, y0 + size / 2, size * 0.41, size * 0.118
    indigo, mint = (139, 92, 246), (94, 230, 192)

    def color(angle):  # тот же переход, что на иконке: фиолетовый справа сверху, мятный слева снизу
        x, y = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        t = min(1, max(0, (y * math.cos(math.radians(35)) - x * math.sin(math.radians(35))) / 2 + 0.5))
        return "#%02x%02x%02x" % tuple(round(a + (b - a) * t) for a, b in zip(indigo, mint))

    box = (cx - radius, cy - radius, cx + radius, cy + radius)
    for angle in range(-20, 285, 2):  # углы по часовой стрелке от «3 часов», как в make_icon.py
        canvas.create_arc(*box, start=-angle, extent=-3, style="arc", width=width, outline=color(angle))
    for angle in (-20, 285):
        x, y = cx + radius * math.cos(math.radians(angle)), cy + radius * math.sin(math.radians(angle))
        canvas.create_oval(x - width / 2, y - width / 2, x + width / 2, y + width / 2, fill=color(angle), outline="")
    dot = size * 0.095
    canvas.create_oval(cx - dot, cy - dot, cx + dot, cy + dot, fill="white", outline="")


class Pill(tk.Canvas):
    """Метка состояния: цветная точка и короткий текст на подложке того же оттенка."""

    def __init__(self, parent, text="", color=MINT):
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, height=26, width=1)
        self.shown = None
        self.set(text, color)

    def set(self, text, color=MINT):
        if (text, color) == self.shown:
            return
        self.shown = (text, color)
        width = tkfont.Font(font=(FONT, 12, "bold")).measure(text) + 34
        self.configure(width=width)
        self.delete("all")
        rounded(self, 0, 0, width, 26, 13, mix(self["bg"], color, 0.16))
        self.create_oval(11, 10, 17, 16, fill=color, outline="")
        self.create_text(24, 13, text=text, fill=color, font=(FONT, 12, "bold"), anchor="w")


def draw_icon(canvas, kind, x, y, color, back):
    """Значок раздела 16×16 из простых линий: значков-шрифтов в Tk нет."""
    line = {"fill": color, "width": 2, "capstyle": "round"}
    if kind == "link":  # монитор
        canvas.create_rectangle(x, y + 1, x + 16, y + 11, outline=color, width=2)
        canvas.create_line(x + 8, y + 11, x + 8, y + 15, **line)
        canvas.create_line(x + 4, y + 15, x + 12, y + 15, **line)
    elif kind == "devices":  # телефон
        canvas.create_rectangle(x + 3, y, x + 13, y + 16, outline=color, width=2)
        canvas.create_line(x + 7, y + 12, x + 9, y + 12, **line)
    elif kind == "chat":  # сообщение
        canvas.create_rectangle(x, y + 1, x + 16, y + 11, outline=color, width=2)
        canvas.create_line(x + 4, y + 11, x + 4, y + 15, x + 9, y + 11, **line)
    else:  # ползунки настроек
        for row, knob in ((3, 10), (8, 4), (13, 11)):
            canvas.create_line(x, y + row, x + 16, y + row, **line)
            canvas.create_oval(x + knob - 3, y + row - 3, x + knob + 3, y + row + 3, fill=color, outline=back, width=1)


class NavItem(tk.Canvas):
    """Пункт меню слева: значок и название раздела. Работает от мыши и с клавиатуры (Tab, затем пробел или Enter)."""

    def __init__(self, parent, kind, text, action):
        super().__init__(parent, bg=parent["bg"], highlightthickness=0, width=196, height=38, cursor="hand2", takefocus=1)
        self.kind, self.text, self.action, self.on, self.over = kind, text, action, False, False
        for event in ("<Button-1>", "<Return>", "<space>"):
            self.bind(event, lambda e: action())
        self.bind("<Enter>", lambda e: self.hover(True))
        self.bind("<Leave>", lambda e: self.hover(False))
        for event in ("<FocusIn>", "<FocusOut>"):
            self.bind(event, lambda e: self.after_idle(self.paint))
        self.paint()

    def hover(self, over):
        self.over = over
        self.paint()

    def select(self, on):
        if on != self.on:
            self.on = on
            self.paint()

    def label(self, text):
        if text != self.text:
            self.text = text
            self.paint()

    def paint(self):
        if not self.winfo_exists():
            return
        self.delete("all")
        base = self.master["bg"]
        fill = mix(base, ACCENT, 0.36) if self.on else mix(base, "#FFFFFF", 0.07) if self.over else base
        focused = self.focus_get() is self
        if fill != base or focused:
            rounded(self, 0, 0, 196, 38, 10, fill, RING if focused else None, 2)
        draw_icon(self, self.kind, 12, 11, "#FFFFFF" if self.on else MUTED, fill)
        self.create_text(40, 19, text=self.text, anchor="w", fill="white" if self.on else TEXT, font=(FONT, 13, "bold" if self.on else "normal"))


def notice(parent, mark, title, text, yes, no=None, badge=None, color=None, careful=False):
    """Наше окно-уведомление вместо системного: значок, заголовок, метка, текст и кнопки. Возвращает True, если нажали главную."""
    color = color or INDIGO
    window = tk.Toplevel(parent)
    window.title("ZenTap")
    window.configure(bg=SURFACE, padx=24, pady=24)
    window.resizable(False, False)
    window.transient(parent)
    answer = []

    def close(ok):
        answer.append(ok)
        window.destroy()

    head = tk.Frame(window, bg=SURFACE)
    head.pack(fill="x")
    icon = tk.Canvas(head, width=48, height=48, bg=SURFACE, highlightthickness=0)
    icon.pack(side="left", padx=(0, 14))
    rounded(icon, 0, 0, 48, 48, 13, mix(SURFACE, color, 0.24))
    icon.create_text(24, 23, text=mark, fill=color, font=(FONT, 20, "bold"))
    words = tk.Frame(head, bg=SURFACE)
    words.pack(side="left", fill="x")
    tk.Label(words, text=title, bg=SURFACE, fg="white", font=(FONT, 16, "bold"), wraplength=280, justify="left").pack(anchor="w")
    if badge:
        Pill(words, badge, color).pack(anchor="w", pady=(6, 0))
    tk.Label(window, text=text, bg=SURFACE, fg=MUTED, font=(FONT, 13), wraplength=344, justify="left").pack(anchor="w", pady=(16, 20))
    buttons = tk.Frame(window, bg=SURFACE)
    buttons.pack(fill="x")
    main = Button(buttons, yes, lambda: close(True), width=166 if no else 344)
    main.pack(side="right")
    if no:
        quiet = Button(buttons, no, lambda: close(False), quiet=True, width=166)
        quiet.height = 40  # в паре кнопки одной высоты
        quiet.configure(height=40)
        quiet.pack(side="left")
    window.protocol("WM_DELETE_WINDOW", lambda: close(False))
    window.bind("<Escape>", lambda event: close(False))
    window.update_idletasks()
    x = parent.winfo_rootx() + (parent.winfo_width() - window.winfo_width()) // 2
    y = parent.winfo_rooty() + (parent.winfo_height() - window.winfo_height()) // 3
    window.geometry(f"+{max(x, 0)}+{max(y, 0)}")
    appear(window)
    window.lift()
    (quiet if careful and no else main).focus_set()  # careful: случайный пробел или Enter не должен ответить «да»
    window.grab_set()
    parent.wait_window(window)
    return bool(answer and answer[0])


class Chat(tk.Frame):
    """Переписка: лента сообщений и строка ввода. send(текст) вызывается, когда человек отправляет сообщение."""

    def __init__(self, parent, send, me="Вы", rows=5):
        super().__init__(parent, bg=parent["bg"])
        self.send, self.me = send, me
        self.log = tk.Text(self, height=rows, width=10, wrap="word", state="disabled", bg=parent["bg"], fg=TEXT, relief="flat", bd=0, highlightthickness=0, font=(FONT, 13), cursor="arrow")
        self.log.tag_configure("me", background=ACCENT, foreground="white")  # выравнивание даёт метка mine на первом знаке строки: иначе заливка тянется на всю ширину
        self.log.tag_configure("them", background=RAISED, foreground="white", rmargin=60, spacing1=3, spacing3=3)
        self.log.tag_configure("who", foreground=MUTED, font=(FONT, 11), spacing1=6)
        self.log.tag_configure("mine", justify="right", lmargin1=60, lmargin2=60, spacing1=3, spacing3=3)
        self.log.tag_configure("hint", foreground=MUTED, font=(FONT, 12))
        self.log.pack(fill="both", expand=True)
        row = tk.Frame(self, bg=parent["bg"])
        row.pack(fill="x", pady=(10, 0))
        Button(row, "Отправить", self._send, width=104).pack(side="right", padx=(8, 0))
        field = Panel(row, FIELD, 10, 10, LINE)
        field.pack(side="left", fill="x", expand=True)
        self.entry = tk.Entry(field.body, font=(FONT, 13), bg=FIELD, fg="white", insertbackground="white", relief="flat", bd=0, highlightthickness=0)
        self.entry.pack(fill="x")
        self.entry.bind("<FocusIn>", lambda event: field.glow(RING))
        self.entry.bind("<FocusOut>", lambda event: field.glow(LINE))
        self.entry.bind("<Return>", self._send)
        self.field = field
        self.add("", "Здесь можно переписываться с тем, кто подключён.")

    def _send(self, event=None):
        text = self.entry.get().strip()[:500]
        if text:
            self.entry.delete(0, "end")
            self.add(self.me, text, mine=True)
            self.send(text)

    def add(self, who, text, mine=False):
        self.log.configure(state="normal")
        if who:
            self.log.insert("end", who + "\n", ("who", "mine") if mine else "who")
            if mine:
                self.log.insert("end", "\u200a", "mine")
            self.log.insert("end", f" {text} ", "me" if mine else "them")
            self.log.insert("end", "\n", "mine" if mine else ())
        else:
            self.log.insert("end", text + "\n", "hint")
        self.log.configure(state="disabled")
        self.log.see("end")
        if who and not mine:
            self.field.flash(MINT)  # пришло сообщение — поле ввода на миг загорается


class Main(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("ZenTap")
        appear(self)
        self.configure(bg=INK)
        self.session = None
        if not MAC:  # на Mac значок берётся из самого приложения
            self.icon = ImageTk.PhotoImage(Image.open(ICONS / "window.png"))
            self.iconphoto(True, self.icon)

        self.geometry("1080x680")
        side = tk.Frame(self, bg=SURFACE, width=220, padx=12, pady=20)  # меню разделов слева
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(self, bg=LINE, width=1).pack(side="left", fill="y")
        holder = tk.Frame(self, bg=INK)
        holder.pack(side="left", fill="both", expand=True)
        brand = tk.Canvas(side, bg=SURFACE, highlightthickness=0, width=196, height=36)
        draw_logo(brand, 8, 3, 30)
        brand.create_text(48, 18, text="ZenTap", fill="white", font=(FONT, 17, "bold"), anchor="w")
        brand.pack(pady=(0, 18))
        tk.Label(side, text="App by AKHATOV", bg=SURFACE, fg="#6B7280", font=(FONT, 11)).pack(side="bottom", anchor="w", padx=10)
        tk.Label(side, text="Версия " + update.VERSION, bg=SURFACE, fg=MUTED, font=(FONT, 11)).pack(side="bottom", anchor="w", padx=10, pady=(0, 2))
        self.nav, self.pages, self.guests, self.settings = {}, {}, [], None
        for kind, title, about in (
            ("link", "Подключение", "Управляйте другим компьютером или откройте доступ к этому"),
            ("devices", "Устройства", "Кто сейчас управляет этим компьютером и кому разрешён вход"),
            ("chat", "Чат", "Переписка с тем, кто подключён к этому компьютеру"),
            ("settings", "Настройки", "Сохраняются сразу и отключают подключённые устройства"),
        ):
            self.nav[kind] = NavItem(side, kind, title, lambda kind=kind: self.open(kind))
            self.nav[kind].pack(pady=2)
            page = self.pages[kind] = tk.Frame(holder, bg=INK, padx=32, pady=24)
            head = tk.Frame(page, bg=INK)
            head.pack(fill="x", pady=(0, 16))
            words = tk.Frame(head, bg=INK)
            words.pack(side="left")
            tk.Label(words, text=title, bg=INK, fg="white", font=(FONT, 22, "bold")).pack(anchor="w")
            tk.Label(words, text=about, bg=INK, fg=MUTED, font=(FONT, 13)).pack(anchor="w", pady=(2, 0))
            if kind == "link":
                self.state = Pill(head, "Готов к подключению")
                self.state.pack(side="right")
        link, devices = self.pages["link"], self.pages["devices"]

        alerts = tk.Frame(link, bg=INK)  # предупреждения и новость об обновлении — над карточками
        alerts.pack(fill="x")
        tk.Frame(alerts, bg=INK, height=1).pack()  # без неё рамка не сжимается, когда строки убраны
        self.warning = self._note(alerts, "", WARN, FULL)
        self.warning.configure(cursor="hand2", font=(FONT, 12, "bold"))
        self.warning.bind("<Button-1>", lambda event: self._open_settings())
        self.fresh = None  # (версия, ссылка, что нового), когда вышло обновление
        self.auto_tried = self.by_hand = False  # сама ставит версию один раз; не вышло — дальше только по нажатию
        self.auto = zentap.Access(zentap.DATA).settings["auto_update"]  # настройка «Обновляться самой»
        self.news = self._note(alerts, "", INDIGO, FULL)
        self.news.configure(cursor="hand2", font=(FONT, 12, "bold"))
        self.news.bind("<Button-1>", lambda event: self._update())
        self.updating = self.swap = self.update_failed = None  # идёт ли установка; готовая замена; не вышло
        threading.Thread(target=self._look_for_update, daemon=True).start()

        cards = tk.Frame(link, bg=INK)
        cards.pack(fill="x", pady=(0, 16))
        _, _, _, password = zentap.credentials(zentap.DATA)
        self.address, self.looked = zentap.lan_address(), time.monotonic()
        mine = self._card(cards, "Этот компьютер", side="left", anchor="n")
        self.id_field = self._value(mine, "ID", zentap.show_id(zentap.computer_id(self.address)), self._refresh_id)
        self.password_field = self._value(mine, "Пароль", zentap.show_password(password), self._refresh_password)
        self._note(mine, "Введите их в ZenTap на iPhone или втором компьютере в той же сети Wi-Fi. Никому не показывайте: они дают полный доступ.").pack(anchor="w", pady=(20, 9))
        self.far = None  # ID для подключения через интернет: через посредника или Tailscale
        self.network = None  # (адрес, ID через интернет), только что прочитанные в фоне
        self.far_note = self._note(mine, "", INDIGO)
        self.far_note.configure(cursor="hand2")
        self.far_note.bind("<Button-1>", lambda event: self._copy_far())

        other = self._card(cards, "Управлять другим компьютером", side="right", anchor="n")
        self.id_entry = self._entry(other, "ID компьютера")
        self.password_entry = self._entry(other, "Пароль")
        self.id_entry.bind("<Return>", lambda event: self.password_entry.focus_set())
        self.password_entry.bind("<Return>", lambda event: self.connect())
        self.connect_button = Button(other, "Подключиться", self.connect)
        self.connect_button.pack(fill="x", pady=(16, 0))
        self.status = self._note(other, "", WARN)

        recent = self._card(link, "Недавние", FULL, anchor="w")
        self.recent_card = recent.master
        self.recent_box = tk.Frame(recent, bg=SURFACE)
        self.recent_box.pack(fill="x")
        self._show_recent()

        # Кто сейчас управляет этим компьютером: отключить можно в любую секунду
        guests = self._card(devices, "Сейчас подключено", FULL)
        self.guests_card = guests.master
        self.guest_rows = tk.Frame(guests, bg=SURFACE)
        self.guest_rows.pack(fill="x")
        self._note(guests, "Пока вы сами двигаете мышью, управляете только вы. «Запретить вход» не пустит устройство, пока ZenTap не перезапустят.", wrap=FULL - 44).pack(anchor="w", pady=(4, 0))
        known = self._card(devices, "Знакомые устройства", FULL)
        self.known_box = tk.Frame(known, bg=SURFACE)
        self.known_box.pack(fill="x")

        talk = self._card(self.pages["chat"], None, FULL)
        self.chat = Chat(talk, lambda text: self._order({"say": text}), rows=19)
        self.chat.pack(fill="x")
        self._show_guests([])
        self.open("link")

        # Через эту связь приём подключений спрашивает, пускать ли новое устройство
        self.control, self.link, self.asks = socket.create_server(("127.0.0.1", 0)), None, queue.SimpleQueue()
        threading.Thread(target=self._listen, daemon=True).start()
        self.host = start_host(self.control.getsockname()[1])
        self.protocol("WM_DELETE_WINDOW", self.quit_app)
        if MAC:
            self.createcommand("tk::mac::Quit", self.quit_app)  # ⌘Q идёт через ту же проверку
        self._watch()
        self.update()  # размер окна считается по содержимому, и только потом закрепляется
        self.resizable(False, False)

    def _card(self, parent, title, width=CARD, **where):
        panel = Panel(parent, SURFACE, 14, 20, LINE, width=width)
        panel.pack(**(where or {"pady": (0, 16)}))
        if title:
            tk.Label(panel.body, text=title, bg=SURFACE, fg=MUTED, font=(FONT, 13, "bold")).pack(anchor="w", pady=(0, 8))
        return panel.body

    def _value(self, parent, title, value, refresh):
        tk.Label(parent, text=title, bg=SURFACE, fg=MUTED, font=(FONT, 12)).pack(anchor="w", pady=(6, 0))
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x")
        field = tk.Entry(row, font=(FONT, 22, "bold"), width=9, relief="flat", bd=0, readonlybackground=SURFACE, fg="white", highlightthickness=0)
        field.insert(0, value)
        field.configure(state="readonly")  # поле, а не надпись, чтобы значение можно было выделить и скопировать
        field.pack(side="left")

        def copy():
            self.clipboard_clear()
            self.clipboard_append(field.get().replace(" ", ""))
            button.label("Скопировано")
            self.after(1400, lambda: button.label("Копировать"))

        button = Button(row, "Копировать", copy, quiet=True, width=114)
        button.pack(side="right")
        again = Button(row, "↻", refresh, quiet=True, width=32)  # кружок «обновить» сбоку от значения
        again.radius = 16
        again.pack(side="right", padx=(0, 8))
        return field

    def _refresh_id(self):
        """ID — адрес компьютера в сети, выдумать новый нельзя: перечитываем сеть и показываем, какой он сейчас."""
        try:
            changed = zentap.lan_address() != self.address
        except OSError:
            return self._say("Сети сейчас нет. ID появится, когда компьютер подключится к Wi-Fi.", WARN)
        self.looked = 0  # новый адрес покажет ближайшая проверка сети — сразу, а не через 5 секунд
        if not changed:
            self._show(self.id_field, self.id_field.get())
            self._say("ID прежний. Он зависит от сети: станет другим, если подключиться к другому Wi-Fi.", MUTED)

    def _show_far(self, copied=False):
        """Строка «ID через интернет»: видна, пока на компьютере включён Tailscale."""
        if self.far:
            number = zentap.show_id(self.far)
            self.far_note.configure(text=f"ID через интернет: {number}" + (" — скопирован." if copied else ". Работает из любой сети" + self._far_condition() + ". Нажмите, чтобы скопировать."))
            self.far_note.pack(anchor="w")
        else:
            self.far_note.pack_forget()

    def _far_condition(self):
        """Что нужно, чтобы ID через интернет работал: зависит от того, как компьютер виден снаружи."""
        if self.far < 10_000_000:  # через посредника
            return ""
        if ipaddress.ip_address(zentap.id_address(str(self.far))) in zentap.FAR:
            return ", когда Tailscale включён и на втором устройстве"
        return f", когда на роутере открыт порт {zentap.PORT} на адрес {self.address}"

    def _copy_far(self):
        if not self.far:  # Tailscale выключили, пока тянулись к строке
            return
        self.clipboard_clear()
        self.clipboard_append(str(self.far))
        self._show_far(copied=True)
        self.after(1400, self._show_far)

    def _refresh_password(self):
        self.show_password(zentap.new_password(zentap.DATA, len(self.password_field.get().replace(" ", "")) > 4))

    def _entry(self, parent, title):
        tk.Label(parent, text=title, bg=SURFACE, fg=MUTED, font=(FONT, 12)).pack(anchor="w", pady=(8, 6))
        panel = Panel(parent, FIELD, 10, 10, LINE)
        panel.pack(fill="x")
        entry = tk.Entry(panel.body, font=(FONT, 16), bg=FIELD, fg="white", insertbackground="white", relief="flat", bd=0, highlightthickness=0)
        entry.pack(fill="x")
        entry.bind("<FocusIn>", lambda event: panel.glow(RING), add=True)
        entry.bind("<FocusOut>", lambda event: panel.glow(LINE), add=True)
        entry.panel = panel
        return entry

    def _listen(self):
        while True:  # после каждого перезапуска приём подключений связывается заново
            self.link, _ = self.control.accept()
            for line in self.link.makefile("r", encoding="utf-8"):
                self.asks.put(json.loads(line))

    def show_password(self, password):
        """Показывает новый пароль и перезапускает приём подключений, чтобы он начал действовать."""
        self._show(self.password_field, zentap.show_password(password))
        self.restart_host()

    def _show(self, field, value):
        """Ставит в поле новое значение; оно заметно «загорается» мятным."""
        field.configure(state="normal")
        field.delete(0, "end")
        field.insert(0, value)
        field.configure(state="readonly")
        animate(field, 900, lambda t: field.configure(fg=mix(MINT, "#FFFFFF", t)))

    def restart_host(self):
        # Приём подключений читает пароль и настройки при запуске
        self.guests = []
        self.host.terminate()
        self.host.wait(5)
        self.host = start_host(self.control.getsockname()[1])

    def _show_recent(self):
        for row in self.recent_box.winfo_children():
            row.destroy()
        recent = zentap.load_json(zentap.DATA / "recent.json", [])
        recent = [entry for entry in recent if entry.get("fp")]  # записи прежних версий без отпечатка: туда входят паролем заново
        for entry in recent[:4]:
            Button(self.recent_box, entry["id"], lambda entry=entry: self.connect(entry["id"], entry["token"], entry["fp"]), quiet=True, width=160).pack(side="left", padx=(0, 10))
        self.recent_card.pack(anchor="w") if recent else self.recent_card.pack_forget()

    def _remember(self, session, keep=True):
        """Кладёт компьютер в начало списка недавних (или убирает, если ключ больше не подходит)."""
        shown = zentap.show_id(session.number)
        recent = [e for e in zentap.load_json(zentap.DATA / "recent.json", []) if e["id"] != shown]
        # shortcut: рядом с ID хранится ключ входа (не пароль), файл доступен только владельцу; перенести в системную связку ключей, если компьютером пользуются несколько человек
        zentap.save_json(zentap.DATA / "recent.json", ([{"id": shown, "token": session.token, "fp": session.fingerprint}] if keep else []) + recent[:4])
        self._show_recent()

    def _note(self, parent, text, color=MUTED, wrap=CARD - 44):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, font=(FONT, 12), justify="left", anchor="w", wraplength=wrap)

    def _say(self, text, color=WARN):
        """Сообщение под кнопкой; пустое — строка убирается и не оставляет дыры."""
        if text and text != self.status["text"]:  # новое сообщение проявляется, а не выскакивает
            animate(self.status, 260, lambda t: self.status.configure(fg=mix(SURFACE, color, t)))
        self.status.configure(text=text)
        self.status.pack(anchor="w", pady=(10, 0)) if text else self.status.pack_forget()

    def _watch(self):
        """Следит за разрешениями macOS и за тем, жив ли приём подключений."""
        while not self.asks.empty():
            ask = self.asks.get()
            if "guests" in ask:
                self._show_guests(ask["guests"])
                continue
            if "chat" in ask:
                self.chat.add(ask["from"], ask["chat"])
                self.deiconify()
                self.lift()
                self.open("chat")
                continue
            self.lift()
            self.focus_force()
            ok = notice(self, "?", f"«{ask['name']}» хочет управлять этим компьютером", "Разрешайте, только если это ваше устройство. Пароль оно уже ввело верно.", "Разрешить", "Отклонить", color=MINT, careful=True)
            self._order({"answer": ask["ask"], "ok": ok})
        if time.monotonic() - self.looked > 5:
            # ID — это адрес в сети: сменили Wi-Fi — он другой. Показываем новый, иначе по старому не войти.
            self.looked = time.monotonic()
            threading.Thread(target=self._look_at_network, daemon=True).start()  # в фоне: окно не замирает, если система отвечает долго
        if self.network:
            (address, far), self.network = self.network, None
            if far != self.far:
                self.far = far
                self._show_far()
            if address != self.address:
                self.address = address
                self._show(self.id_field, zentap.show_id(zentap.computer_id(address)))
                self._say("Сеть сменилась — у этого компьютера новый ID. Вводите на телефоне его.", MUTED)  # приём подключений слушает все сети сразу, перезапуск оборвал бы работающее устройство
        problems = []
        if self.host.poll() is not None:
            self.guests = []  # приём подключений не работает — значит, никто не подключён
            problems.append("Приём подключений не запустился: возможно, ZenTap уже открыт.")
        elif MAC:
            import Quartz

            missing = [name for name, ok in (
                ("«Универсальный доступ»", zentap.input_allowed()),
                ("«Запись экрана»", Quartz.CGPreflightScreenCaptureAccess()),
            ) if not ok]
            if missing:
                problems.append(f"Разрешите ZenTap {' и '.join(missing)} в Системных настройках, затем перезапустите его. Нажмите, чтобы открыть настройки.")
        if problems:
            self.state.set("Нужно внимание", WARN)
        elif self.guests:
            self.state.set("Подключено: " + ", ".join(guest["name"] for guest in self.guests)[:14], INDIGO)
        else:
            self.state.set("Готов к подключению")
        if problems:
            self.warning.configure(text="\n".join(problems))
            self.warning.pack(anchor="w", pady=(0, 12))
        else:
            self.warning.pack_forget()
        if self.swap:  # обновление скачано и проверено: закрываемся, замена ждёт только этого
            try:
                update.launch(self.swap)
            except OSError:  # система не дала заменить программу
                traceback.print_exc()
                self.swap, self.update_failed = None, True
            else:
                self.host.terminate()
                self.destroy()
                return
        if self.update_failed:
            self.update_failed = self.updating = None
            if self.by_hand:
                self.news.configure(text="Обновление не удалось поставить само. Открываю страницу, где его можно скачать.")
                webbrowser.open(self.fresh[1])
            else:  # никто не нажимал: страницу без спроса не открываем
                self.news.configure(text=f"Вышла версия {self.fresh[0]}, но сама она не поставилась. Нажмите, чтобы обновить.")
        elif self.updating:
            percent = f" {min(99, update.downloaded() * 100 // self.fresh[3])}%" if self.fresh[3] else ""
            self.news.configure(text=f"Скачиваю версию {self.fresh[0]}…{percent} Программа перезапустится сама.")
        elif self.auto and update.install_now(self.fresh, self.guests, any(isinstance(w, Viewer) for w in self.winfo_children()), self.auto_tried):
            self.auto_tried = True
            self.news.pack(anchor="w", pady=(0, 12))
            self._update(by_hand=False)
        elif self.fresh and not self.news.winfo_ismapped() and (self.auto_tried or not self.auto or not update.automatic(self.fresh)):
            notes = f"\nЧто нового: {self.fresh[2]}" if self.fresh[2] else ""
            action = "Нажмите — обновится само." if update.automatic(self.fresh) else "Нажмите, чтобы скачать."
            self.news.configure(text=f"Вышла версия {self.fresh[0]} — у вас {update.VERSION}. {action}{notes}")
            self.news.pack(anchor="w", pady=(0, 12))
            self.after(600, self._offer_update)  # и один раз говорим об этом заметно, окном
        self.after(500, self._watch)

    def _look_at_network(self):
        try:  # окно рисует только главный поток, поэтому здесь лишь запоминаем ответ
            found = zentap.addresses()
            self.network = zentap.pick_address(found), zentap.internet_id(zentap.DATA, found)
        except OSError:  # сети сейчас нет вовсе — ждём, пока появится
            pass

    def _offer_update(self):
        """Всплывающее уведомление о новой версии: что нового и кнопка, которая сразу её ставит."""
        version, _, notes = self.fresh[:3]
        self.deiconify()
        self.lift()
        auto = update.automatic(self.fresh)
        text = (f"Что нового:\n{notes}\n\n" if notes else "") + f"У вас версия {update.VERSION}. " + ("ZenTap скачает обновление и перезапустится сам." if auto else "Откроется страница загрузки.")
        if notice(self, "↑", "Доступно обновление", text, "Обновить" if auto else "Скачать", "Позже", badge=f"версия {version}", color=MINT):
            self._update()

    def _update(self, by_hand=True):
        """Скачать, проверить, заменить программу и открыть её снова — по нажатию или самой, когда вышла версия."""
        if not self.fresh or self.updating:
            return
        self.by_hand = by_hand
        if not update.automatic(self.fresh):
            webbrowser.open(self.fresh[1])
        elif self.guests:
            self._say("Обновление поставится, когда отключится устройство, которое управляет этим компьютером.")
        else:
            self.updating = True
            threading.Thread(target=self._prepare_update, daemon=True).start()

    def _prepare_update(self):
        try:  # окно рисует только главный поток, поэтому здесь лишь запоминаем итог
            self.swap = update.prepare(self.fresh)
        except Exception:
            traceback.print_exc()
            self.update_failed = True

    def _look_for_update(self):
        while not self.fresh:  # окно рисует только главный поток, поэтому здесь лишь запоминаем ответ
            self.fresh = update.check()
            time.sleep(15 * 60)  # новую версию замечаем за четверть часа, не дожидаясь перезапуска

    def _order(self, order):
        """Распоряжение приёму подключений: ответ на запрос, отключить устройство, сообщение в чат."""
        if self.link:
            try:
                self.link.sendall((json.dumps(order) + "\n").encode())
            except OSError:  # приём подключений как раз перезапускается
                pass

    def _show_guests(self, guests):
        """Раздел «Устройства»: кто управляет компьютером, с кнопками «Написать», «Отключить» и «Запретить вход»."""
        arrived = [guest for guest in guests if guest not in self.guests]
        self.guests = guests
        self.nav["devices"].label("Устройства" + (f"  ·  {len(guests)}" if guests else ""))
        for row in self.guest_rows.winfo_children():
            row.destroy()
        if not guests:
            self._note(self.guest_rows, "Сейчас никто не подключён.").pack(anchor="w", pady=(0, 6))
        for guest in guests:
            panel = Panel(self.guest_rows, FIELD, 10, 12, LINE)
            panel.pack(fill="x", pady=(0, 8))
            row = panel.body
            mark = tk.Canvas(row, width=36, height=36, bg=FIELD, highlightthickness=0)
            mark.pack(side="left")
            rounded(mark, 0, 0, 36, 36, 10, mix(FIELD, ACCENT, 0.35))
            rounded(mark, 12, 8, 24, 28, 3, INDIGO, back=mix(FIELD, ACCENT, 0.35))  # условный значок устройства
            rounded(mark, 14, 10, 22, 24, 1, mix(FIELD, ACCENT, 0.35), back=INDIGO)
            who = tk.Frame(row, bg=FIELD)
            who.pack(side="left", padx=(12, 0))
            tk.Label(who, text=guest["name"][:16], bg=FIELD, fg="white", font=(FONT, 14, "bold"), anchor="w").pack(anchor="w")
            tk.Label(who, text=guest["address"], bg=FIELD, fg=MUTED, font=(FONT, 12), anchor="w").pack(anchor="w")
            Button(row, "Запретить вход", lambda guest=guest: self._order({"kick": guest["device"], "forbid": True}), quiet=True, danger=True, width=144).pack(side="right")
            Button(row, "Отключить", lambda guest=guest: self._order({"kick": guest["device"]}), quiet=True, width=104).pack(side="right", padx=8)
            Button(row, "Написать", lambda: self.open("chat"), quiet=True, width=96).pack(side="right")
            Pill(row, "на связи").pack(side="right", padx=10)
        if arrived:  # подключение не должно пройти незаметно
            self.deiconify()
            self.lift()
            self.open("devices")
            self.guests_card.flash(MINT, 1200)

    def _show_known(self):
        """Устройства, которым вход уже разрешали: они входят без запроса."""
        for row in self.known_box.winfo_children():
            row.destroy()
        names = sorted(set(zentap.load_json(zentap.DATA / "devices.json", {}).values()))
        if not names:
            self._note(self.known_box, "Пока ни одного. Устройство появится здесь после первого разрешённого входа.", wrap=FULL - 44).pack(anchor="w")
            return
        Button(self.known_box, "Забыть все", self._forget, quiet=True, danger=True, width=110).pack(side="right", padx=(14, 0))
        self._note(self.known_box, "Входят сразу, без запроса: " + ", ".join(names), TEXT, FULL - 190).pack(side="left")

    def _forget(self):
        zentap.save_json(zentap.DATA / "devices.json", {})
        self.restart_host()
        self._show_known()

    def open(self, kind):
        """Показывает раздел: link — подключение, devices, chat или settings."""
        for name, page in self.pages.items():
            self.nav[name].select(name == kind)
            page.pack(fill="both", expand=True) if name == kind else page.pack_forget()
        if kind == "settings":  # строится заново: значения могли поменяться
            if self.settings:
                self.settings.destroy()
            self.settings = Settings(self.pages[kind], self)
            self.settings.pack(anchor="w")
        elif kind == "devices":
            self._show_known()
        elif kind == "chat":
            self.chat.entry.focus_set()

    def _open_settings(self):
        if MAC:
            subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])

    def connect(self, computer_id=None, token=None, fingerprint=None):
        if self.session:
            return
        try:
            self.session = viewer.Session(computer_id or self.id_entry.get(), self.password_entry.get(), token, fingerprint=fingerprint)
        except ValueError:
            self._say("Проверьте ID: это число из окна ZenTap на другом компьютере.")
            self.id_entry.panel.shake()
            return
        # свои адреса берём уже известные: новый запрос сети без сети упал бы и оставил кнопку нерабочей
        own = [self.address] + ([zentap.id_address(str(self.far))] if self.far and self.far >= 10_000_000 else [])
        if reason := viewer.impossible(self.session.address, [guest["address"] for guest in self.guests], own):
            self.session = None
            self._say(reason)
            self.id_entry.panel.shake()
            return
        self._say("")
        self.connect_button.label("Подключаюсь")
        self.session.start()
        self._wait_for_session()

    def _wait_for_session(self):
        session = self.session
        button = self.connect_button
        if session.connected:
            self._say("")
            self._remember(session)
            # Успех: кнопка и поля на миг становятся мятными, и только потом открывается окно управления
            button.label("Подключено")
            button.paint(GOOD)
            for entry in (self.id_entry, self.password_entry):
                entry.panel.flash(MINT)

            def open_viewer():
                self.session = None
                button.label("Подключиться")
                button.fade(button.colors[0])
                Viewer(self, session)

            self.after(450, open_viewer)
        elif not session.is_alive():
            self.session = None
            button.label("Подключиться")
            button.fade(button.colors[0])
            if session.refused and not session.password:  # входили сохранённым ключом, а пароль там сменили
                self._remember(session, keep=False)
                self._say("Пароль на том компьютере сменился. Введите ID и новый пароль.")
                self.password_entry.panel.shake()
            else:
                self._say(session.error)
                (self.password_entry if session.refused else self.id_entry).panel.shake()
        else:
            if session.waiting:
                self._say("Подтвердите подключение на том компьютере или на телефоне его хозяина.", MUTED)
            # Пока ждём, кнопка «дышит», а точки бегут — видно, что программа не зависла
            beat = time.monotonic()
            button.label(("Ждём разрешения" if session.waiting else "Подключаюсь") + "." * (int(beat * 3) % 4))
            button.paint(mix(PRESSED, ACCENT, 0.5 + 0.5 * math.sin(beat * 4)))
            self.after(33, self._wait_for_session)

    def quit_app(self):
        if self.guests:
            # Тот, кто управляет этим компьютером, не должен закрыть ZenTap и оборвать связь
            self.deiconify()
            self.lift()
            self.open("link")
            self._say("ZenTap нельзя закрыть, пока этим компьютером управляет другое устройство. Сначала отключите его.")
            self.connect_button.fade(BAD)
            self.after(700, lambda: self.connect_button.fade(self.connect_button.colors[0]))
            return
        self.host.terminate()
        self.destroy()


class Settings(tk.Frame):
    """Раздел «Настройки». Каждая смена сохраняется сразу; всё, кроме самообновления, перезапускает приём подключений."""

    WIDTH = FULL

    def __init__(self, parent, main):
        super().__init__(parent, bg=INK)
        self.main, self.values = main, zentap.Access(zentap.DATA).settings

        access = self._section()
        self._row(access, "Спрашивать разрешение", "Новое устройство войдёт только после вашего «Разрешить».",
                  lambda row: Toggle(row, self.values["confirm"], lambda on: self._set("confirm", bool(on))))
        self._row(access, "Только просмотр", "Экран видно, но мышь и клавиатура не слушаются.",
                  lambda row: Toggle(row, self.values["view_only"], lambda on: self._set("view_only", bool(on))), last=True)

        look = self._section()
        levels = list(zentap.QUALITY)
        self._row(look, "Качество картинки", "Чётче — нужна сеть быстрее.",
                  lambda row: Switch(row, ("Лёгкая", "Обычная", "Чёткая"), levels.index(self.values["quality"]), lambda i: self._set("quality", levels[i]), segment=84))
        self._row(look, "Запускать при входе", "ZenTap откроется сам после включения компьютера.",
                  lambda row: Toggle(row, autostart(), lambda on: autostart(bool(on))))
        self._row(look, "Обновляться самой", "Новая версия ставится без нажатия, когда никто не подключён.",
                  lambda row: Toggle(row, self.values["auto_update"], lambda on: self._set("auto_update", bool(on))), last=True)

        own = self._section()
        digits = len(main.password_field.get().replace(" ", ""))
        self._row(own, "Длина пароля", "Смена длины создаёт новый пароль и отключает все устройства.",
                  lambda row: Switch(row, ("4 цифры", "6 цифр"), 0 if digits == 4 else 1, lambda strong: main.show_password(zentap.new_password(zentap.DATA, strong))))
        self.problem = self._row(own, "Свой пароль", "От 4 до 8 цифр.", self._own, last=True)

    def _own(self, row):
        line = tk.Frame(row, bg=SURFACE)
        Button(line, "Сохранить", self._save_password, width=112).pack(side="right", padx=(10, 0))
        panel = Panel(line, FIELD, 10, 10, LINE, width=170)
        panel.pack(side="left")
        self.password = tk.Entry(panel.body, font=(FONT, 15), bg=FIELD, fg="white", insertbackground="white", relief="flat", bd=0, highlightthickness=0)
        self.password.pack(fill="x")
        self.password.bind("<FocusIn>", lambda event: panel.glow(RING))
        self.password.bind("<FocusOut>", lambda event: panel.glow(LINE))
        self.password.bind("<Return>", lambda event: self._save_password())
        return line

    def _section(self):
        """Карточка с группой настроек; возвращает то, куда класть строки."""
        panel = Panel(self, SURFACE, 14, 8, LINE, width=self.WIDTH)
        panel.pack(anchor="w", pady=(0, 10))
        return panel.body

    def _row(self, parent, title, note, control, last=False):
        """Строка настройки: название и пояснение слева, переключатель справа, под ней — тонкая черта. Возвращает пояснение."""
        row = tk.Frame(parent, bg=SURFACE)
        row.pack(fill="x", pady=3, padx=10)
        right = control(row)
        right.pack(side="right", padx=(14, 0))
        words = tk.Frame(row, bg=SURFACE)
        words.pack(side="left", fill="x")
        tk.Label(words, text=title, bg=SURFACE, fg="white", font=(FONT, 14), anchor="w").pack(anchor="w")
        hint = tk.Label(words, text=note, bg=SURFACE, fg=MUTED, font=(FONT, 12), anchor="w", justify="left", wraplength=self.WIDTH - 90 - right.winfo_reqwidth())
        hint.pack(anchor="w", pady=(2, 0))
        if not last:
            tk.Frame(parent, bg=LINE, height=1).pack(fill="x", padx=10)
        return hint

    def _set(self, name, value):
        self.values[name] = value
        zentap.save_json(zentap.DATA / "settings.json", self.values)
        if name == "auto_update":  # касается только окна: подключённых не трогаем
            self.main.auto = value
        else:
            self.main.restart_host()

    def _save_password(self):
        try:
            self.main.show_password(zentap.set_password(zentap.DATA, self.password.get()))
        except ValueError:
            self.problem.configure(text="Пароль — от 4 до 8 цифр, без букв.", fg=WARN)
        else:
            self.password.delete(0, "end")
            self.problem.configure(text="Пароль сохранён и уже действует.", fg=MINT)


class Viewer(tk.Toplevel):
    """Окно с экраном другого компьютера: мышь и клавиатура в нём управляют тем компьютером."""

    def __init__(self, master, session):
        super().__init__(master)
        appear(self)
        self.session = session
        self.title(f"ZenTap — {session.address}")
        self.geometry("1100x720")
        self.minsize(1000, 520)  # уже — кнопки панели не помещаются
        self.configure(bg=INK)
        bar = tk.Frame(self, bg=SURFACE, padx=14, pady=10)
        bar.pack(fill="x")
        logo = tk.Canvas(bar, width=26, height=26, bg=SURFACE, highlightthickness=0)
        draw_logo(logo, 0, 0, 26)
        logo.pack(side="left")
        tk.Label(bar, text=zentap.show_id(session.number), bg=SURFACE, fg="white", font=(FONT, 14, "bold")).pack(side="left", padx=10)
        self.state = Pill(bar, "Управление")
        self.state.pack(side="left")
        Button(bar, "Отключиться", self._close, quiet=True, danger=True, width=124).pack(side="right")
        tk.Frame(bar, bg=LINE, width=1, height=20).pack(side="right", padx=10)
        Button(bar, "Чат", self._open_chat, quiet=True, width=64).pack(side="right")
        self.sound = Button(bar, "Звук выключен", self._sound, quiet=True, width=136)
        self.sound.pack(side="right", padx=8)
        self.quiet_colors = self.sound.colors
        self.fetch = Button(bar, "Забрать файл", self._fetch, quiet=True, width=128)
        self.fetch.pack(side="right")
        Button(bar, "Отправить файл", self._send_file, quiet=True, width=144).pack(side="right", padx=8)
        for button in bar.winfo_children():  # Tab уходит на тот компьютер и не должен ставить фокус на «Отключиться»
            button.configure(takefocus=0)
        self.chat_window = self.chat = None
        tk.Frame(self, bg=LINE, height=1).pack(fill="x")
        foot = tk.Frame(self, bg=SURFACE, padx=14, pady=7)
        foot.pack(fill="x", side="bottom")
        tk.Frame(self, bg=LINE, height=1).pack(fill="x", side="bottom")
        self.note = tk.Label(foot, bg=SURFACE, fg=MUTED, font=(FONT, 12), anchor="w")
        self.note.pack(side="left", fill="x", expand=True)
        self.clip_seen = self._clipboard()  # то, что уже лежало в буфере, тому компьютеру не отправляем
        self.ticks = 0
        self.canvas = tk.Canvas(self, bg=INK, highlightthickness=0, cursor="arrow")
        self.canvas.pack(fill="both", expand=True)
        self.picture = self.canvas.create_image(0, 0, anchor="nw")
        self.box = None  # где на холсте лежит картинка: x, y, ширина, высота
        self.last = None

        right = "<Button-2>" if MAC else "<Button-3>"
        self.canvas.bind("<Motion>", self._move)
        self.canvas.bind("<B1-Motion>", self._move)
        self.canvas.bind("<ButtonPress-1>", lambda e: (self._move(e), session.send({"t": "down"})))
        # Двойной клик отдельной командой: macOS ждёт в событии номер клика
        self.canvas.bind("<Double-ButtonPress-1>", lambda e: session.send({"t": "click", "b": "left", "n": 2}))
        self.canvas.bind("<ButtonRelease-1>", lambda e: session.send({"t": "up"}))
        self.canvas.bind(right, lambda e: (self._move(e), session.send({"t": "click", "b": "right"})))
        self.canvas.bind("<MouseWheel>", self._scroll)
        self.bind("<Key>", self._key)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.focus_force()
        self._tick()

    def _open_chat(self):
        """Отдельное окно: в окне управления все клавиши уходят на тот компьютер."""
        if self.chat_window and self.chat_window.winfo_exists():
            self.chat_window.lift()
            return
        self.chat_window = window = tk.Toplevel(self)
        appear(window)
        window.title(f"Чат — {self.session.address}")
        window.configure(bg=SURFACE, padx=14, pady=14)
        window.geometry("360x300")
        self.chat = Chat(window, self.session.say)
        self.chat.pack(fill="both", expand=True)
        self.chat.entry.focus_set()

    def _tick(self):
        session = self.session
        if session.frame:
            data, session.frame = session.frame, None
            self.last = Image.open(io.BytesIO(data))
            self.last.load()
        if self.last:
            width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
            scale = min(width / self.last.width, height / self.last.height)
            size = (max(1, int(self.last.width * scale)), max(1, int(self.last.height * scale)))
            box = ((width - size[0]) // 2, (height - size[1]) // 2, *size)
            if box != self.box or data_changed(self, session):
                self.box = box
                self.photo = ImageTk.PhotoImage(self.last.resize(size, Image.BILINEAR))  # ссылка хранится, иначе Tk сотрёт картинку
                self.canvas.itemconfigure(self.picture, image=self.photo)
                self.canvas.coords(self.picture, box[0], box[1])
        title = f"ZenTap — {session.address}"
        state = ("Управление", MINT)
        if session.view_only:
            title += " — только просмотр"
            state = ("Только просмотр", WARN)
        elif session.input_blocked:
            title += " — тот компьютер не выполняет нажатия: ему нужен «Универсальный доступ»"
            state = ("Нажатия не идут", WARN)
        elif session.owner_busy:
            title += " — хозяин сейчас управляет сам, ваши мышь и клавиатура ждут"
            state = ("Хозяин занят", INDIGO)
        self.state.set(*state)
        while session.chat:  # пришло сообщение от хозяина: чат открывается сам
            self._open_chat()
            self.chat.add("Хозяин", session.chat.pop(0))
        if session.connected and title != self.title():  # предупреждение гаснет, когда разрешение дали
            self.title(title)
        self._share_clipboard()
        label = "Звук включён" if session.listening else "Звук выключен"
        if self.sound.text != label:  # включённый звук виден по цвету кнопки, а не только по слову
            self.sound.text = label
            self.sound.colors = tuple(mix(SURFACE, ACCENT, t) for t in (0.34, 0.46, 0.26)) if session.listening else self.quiet_colors
            self.sound.fade(self.sound.colors[0])  # fade, а не paint: иначе цвет перекрасит ещё идущее затухание нажатия
        hint = "Буфер обмена общий: скопируйте текст на одном компьютере и вставьте на другом."
        if session.remote_files and not session.note:
            hint = "На том компьютере скопирован файл «" + session.remote_files[0] + "» — его можно забрать."
        self.note.configure(text=session.note or hint)
        if session.ask:  # тот компьютер спрашивает уже подключённые устройства, пускать ли новое
            session.answer(notice(self, "?", f"«{session.ask[1]}» хочет управлять тем компьютером", "Разрешайте, только если это ваше устройство.", "Разрешить", "Отклонить", color=MINT, careful=True))
        if session.is_alive():
            self.after(15, self._tick)
        else:
            notice(self.master, "!", "Связь завершена", session.error, "Понятно", color=INDIGO)
            self.destroy()

    def _clipboard(self):
        try:
            return self.clipboard_get()
        except tk.TclError:  # буфер пуст или в нём не текст
            return None

    def _share_clipboard(self):
        session = self.session
        if session.clip is not None:  # скопировано там — кладём себе
            self.clip_seen, session.clip = session.clip, None
            self.clipboard_clear()
            self.clipboard_append(self.clip_seen)
        self.ticks += 1
        if self.ticks % 40 == 0 and not session.view_only:  # раз в полсекунды: скопировано здесь — отправляем туда
            text = self._clipboard()
            if text and text != self.clip_seen and len(text) <= zentap.CLIP_LIMIT:
                self.clip_seen = text
                session.send({"t": "clip", "s": text})

    def _sound(self):
        self.session.listen(not self.session.listening)

    def _send_file(self):
        path = filedialog.askopenfilename(parent=self, title="Отправить файл на тот компьютер")
        if path:
            self.session.upload(path)

    def _fetch(self):
        if self.session.remote_files:
            self.session.note = ""
            self.session.send({"t": "fetch"})
        else:
            self.session.note = "Сначала скопируйте файл на том компьютере: выделите его и нажмите " + ("⌘C." if MAC else "Ctrl+C.")

    def _move(self, event):
        if self.box:
            x, y, width, height = self.box
            self.session.send({"t": "pos", "x": (event.x - x) / width, "y": (event.y - y) / height})

    def _scroll(self, event):
        # Mac присылает мелкие шаги, Windows — кратные 120
        self.session.send({"t": "scroll", "dx": 0, "dy": event.delta * 10 if MAC else event.delta / 4})

    def _key(self, event):
        command = viewer.key_command(event.keysym, event.char, event.state, event.keycode)
        if command:
            self.session.send(command)

    def _close(self):
        self.session.close()
        self.destroy()


def data_changed(window, session):
    """Нужно ли перерисовать: пришёл новый кадр с прошлого раза."""
    changed = window.last is not getattr(window, "_drawn", None)
    window._drawn = window.last
    return changed


if __name__ == "__main__":
    if "--host" in sys.argv:
        port = int(sys.argv.pop(sys.argv.index("--host") + 1))
        sys.argv.remove("--host")
        run_host(port)
    else:
        Main().mainloop()
