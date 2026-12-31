"""ZenTap: показывает экран этого компьютера на iPhone и выполняет команды с него.

Запуск: python zentap.py [адрес]
адрес — что записать в QR-код, если автоматически выбран не тот (например, адрес Tailscale).
"""
import asyncio
import base64
import datetime
import hashlib
import hmac
import io
import ipaddress
import json
import os
import secrets
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from pathlib import Path
from urllib.parse import unquote, urlencode
from urllib.request import urlopen

import qrcode
from PIL import ImageChops
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from pynput.keyboard import Controller as Keyboard, Key, KeyCode
from pynput.mouse import Button, Controller as Mouse
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

import clipboard
import relay

MAC = sys.platform == "darwin"
if MAC:
    from screen_mac import Screen
else:
    from screen_mss import Screen

PORT = 8765
RELAY = os.environ.get("ZENTAP_RELAY", "")  # адрес своего сервера-посредника; пусто — из интернета только через Tailscale
RELAYED = set()  # локальные порты соединений, пришедших через посредника
# Качество картинки: наибольшая ширина кадра и качество JPEG
QUALITY = {"low": (1280, 50), "normal": (2560, 80), "high": (3840, 92)}  # ширина кадра и качество JPEG
# confirm включён сразу: пароль из 4 цифр можно подобрать, перехватив один вход в той же сети, а без «Разрешить» чужое устройство всё равно не войдёт
DEFAULTS = {"quality": "normal", "view_only": False, "confirm": True, "auto_update": True}  # auto_update читает только окно
SAVE = Path.home() / "Downloads" / "ZenTap"  # сюда складываются принятые файлы
CHUNK = 96 * 1024  # файл идёт частями такого размера
CLIP_LIMIT = 200_000  # текст длиннее в общий буфер обмена не передаётся
FILE_LIMIT = 4 << 30
DATA = Path.home() / ".zentap"

# Буквы по коду клавиши, а не по символу: иначе ⌘C не сработает при русской раскладке.
_MAC_CODES = {"a": 0, "z": 6, "x": 7, "c": 8, "v": 9}
_MOD = Key.cmd if MAC else Key.ctrl


def _letter(char):
    return KeyCode.from_vk(_MAC_CODES[char] if MAC else ord(char.upper()))


KEYS = {
    "enter": (Key.enter,),
    "backspace": (Key.backspace,),
    "tab": (Key.tab,),
    "esc": (Key.esc,),
    "up": (Key.up,),
    "down": (Key.down,),
    "left": (Key.left,),
    "right": (Key.right,),
    "copy": (_MOD, _letter("c")),
    "paste": (_MOD, _letter("v")),
    "cut": (_MOD, _letter("x")),
    "undo": (_MOD, _letter("z")),
    "all": (_MOD, _letter("a")),
    "search": (Key.cmd, Key.space) if MAC else (Key.cmd,),
    "windows": (Key.cmd, Key.tab),  # «Представление задач» Windows; на Mac см. Input.handle
    "delete": (Key.delete,),
    "home": (Key.home,),
    "end": (Key.end,),
    "pageup": (Key.page_up,),
    "pagedown": (Key.page_down,),
    "play": (Key.media_play_pause,),
    "prev": (Key.media_previous,),
    "next": (Key.media_next,),
    "mute": (Key.media_volume_mute,),
    "volup": (Key.media_volume_up,),
    "voldown": (Key.media_volume_down,),
}
BUTTONS = {"left": Button.left, "right": Button.right}
SCROLL_STEP = 10 if MAC else 30  # сколько точек пальца в одном шаге прокрутки


class Input:
    """Выполняет команды телефона. Вызывать только из главного потока: этого требует macOS."""

    def __init__(self, box, mouse, keyboard):
        self.box, self.mouse, self.keyboard = box, mouse, keyboard
        self.x = self.y = self.moved = 0.0
        self.scroll = [0.0, 0.0]
        self.held = False

    def cursor(self):
        left, top, width, height = self.box
        x, y = self.mouse.position
        return round((x - left) / width, 4), round((y - top) / height, 4)

    def handle(self, m):
        kind = m["t"]
        if kind == "move":
            self._move(float(m["dx"]), float(m["dy"]))
        elif kind == "pos":
            left, top, width, height = self.box
            self.x = left + min(max(float(m["x"]), 0), 1) * (width - 1)
            self.y = top + min(max(float(m["y"]), 0), 1) * (height - 1)
            self.moved = time.monotonic()
            self.mouse.position = (round(self.x), round(self.y))
        elif kind == "click":
            # macOS ждёт номер клика в событии, Windows сама складывает два клика в двойной
            self.mouse.click(BUTTONS[m["b"]], 2 if MAC and m.get("n") == 2 else 1)
        elif kind == "down":
            self.mouse.press(Button.left)
            self.held = True
        elif kind == "up":
            self.release()
        elif kind == "scroll":
            self._scroll(float(m["dx"]), float(m["dy"]))
        elif kind == "key" and MAC and m["k"] == "windows":
            # Сочетание клавиш Mission Control у каждого своё, а программа есть всегда.
            subprocess.Popen(["open", "-a", "Mission Control"])
        elif kind == "key":
            *modifiers, key = KEYS[m["k"]]
            with self.keyboard.pressed(*modifiers):
                self.keyboard.tap(key)
        elif kind == "text":
            self.keyboard.type(m["s"])
        else:
            raise ValueError(f"неизвестная команда: {kind}")

    def _move(self, dx, dy):
        left, top, width, height = self.box
        now = time.monotonic()
        # Система отдаёт позицию с задержкой, поэтому во время движения считаем её сами.
        if now - self.moved > 0.3:
            self.x, self.y = self.mouse.position
        self.moved = now
        self.x = min(max(self.x + dx * width, left), left + width - 1)
        self.y = min(max(self.y + dy * height, top), top + height - 1)
        self.mouse.position = (round(self.x), round(self.y))

    def _scroll(self, dx, dy):
        self.scroll[0] += dx / SCROLL_STEP
        self.scroll[1] += dy / SCROLL_STEP
        x, y = int(self.scroll[0]), int(self.scroll[1])
        self.scroll[0] -= x
        self.scroll[1] -= y
        if x or y:
            self.mouse.scroll(x if MAC else -x, y)

    def release(self):
        if self.held:
            self.held = False
            self.mouse.release(Button.left)


def input_allowed():
    """Разрешила ли macOS этой программе управлять мышью и клавиатурой."""
    if not MAC:
        return True
    from ApplicationServices import AXIsProcessTrusted

    return bool(AXIsProcessTrusted())


def _jpeg(image, quality):
    out = io.BytesIO()
    # Начиная с «Обычной» цвет не огрубляем: иначе мелкий текст на экране выходит мутным
    image.save(out, "JPEG", quality=quality, subsampling=0 if quality >= 80 else 2)
    return out.getvalue()


def load_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path, value):
    path.parent.mkdir(mode=0o700, exist_ok=True)
    _write_private(path, json.dumps(value, ensure_ascii=False).encode())


def device_id(folder):
    """Случайное имя этого устройства: по нему другой компьютер узнаёт, что оно уже подключалось."""
    path = folder / "device"
    if not path.exists():
        folder.mkdir(mode=0o700, exist_ok=True)
        _write_private(path, secrets.token_hex(16).encode())
    return path.read_text()


class Incoming:
    """Принимает один файл частями и кладёт его в папку, не затирая то, что там уже есть."""

    def __init__(self, folder, name, size):
        if not 0 <= size <= FILE_LIMIT:
            raise ValueError("файл слишком большой")
        folder.mkdir(parents=True, exist_ok=True)
        name = Path(str(name).replace("\\", "/")).name.strip().lstrip(".") or "файл"  # только имя: чужой путь не должен увести запись из папки
        target, copy = folder / name, 2
        while target.exists():
            target = folder / f"{Path(name).stem} ({copy}){Path(name).suffix}"
            copy += 1
        self.target, self.left = target, size
        self.part = target.with_name(target.name + ".part")
        self.file = open(self.part, "wb")
        if size == 0:
            self._finish()

    def feed(self, data):
        """Дописывает часть; True — файл принят целиком."""
        if len(data) > self.left:
            raise ValueError("пришло больше, чем обещано")
        self.file.write(data)
        self.left -= len(data)
        if self.left == 0:
            self._finish()
        return self.left == 0

    def _finish(self):
        self.file.close()
        self.part.rename(self.target)

    def cancel(self):
        """Обрыв передачи: недокачанный файл не остаётся."""
        self.file.close()
        self.part.unlink(missing_ok=True)


async def send_files(ws, paths):
    """Отдаёт устройству файлы, скопированные на этом компьютере."""
    try:
        for path in map(Path, paths):
            if not path.is_file():
                continue
            # shortcut: размер читается один раз; если файл в это время дописывают, приёмник получит обрезанную копию
            left = path.stat().st_size
            await ws.send(json.dumps({"file": {"name": path.name, "size": left}}))
            with open(path, "rb") as file:
                while left and (chunk := file.read(min(CHUNK, left))):
                    left -= len(chunk)
                    await ws.send(json.dumps({"data": base64.b64encode(chunk).decode()}))
    except ConnectionClosed:
        pass


async def share_clipboard(seconds=1):
    """Следит за буфером обмена компьютера и рассылает скопированное подключённым устройствам."""
    while True:
        await asyncio.sleep(seconds)
        try:
            state = clipboard.state()
            if state == access.clip_state:
                continue
            access.clip_state = state
            access.copied = [path for path in clipboard.files() if Path(path).is_file()]
            if access.settings["view_only"]:
                continue
            await access.tell({"files": [Path(path).name for path in access.copied]})
            text = None if access.copied else clipboard.text()
            if text and len(text) <= CLIP_LIMIT:
                await access.tell({"clip": text})
        except Exception:  # буфер обмена не должен ронять приём подключений
            traceback.print_exc()


class Access:
    """Настройки и доверенные устройства запущенного приёма подключений.

    Наша защита поверх пароля: новое устройство входит, только когда хозяин нажмёт «Разрешить» —
    в окне ZenTap на компьютере или на своём уже подключённом телефоне.
    """

    def __init__(self, folder=None, on_ask=None):
        self.folder, self.on_ask = folder, on_ask
        self.on_guests = None  # кому сообщать, кто сейчас подключён
        self.on_chat = None  # кому отдавать сообщения чата от подключённых
        self.names, self.blocked = {}, set()  # кто есть кто из подключённых; кому хозяин закрыл вход
        self.settings = {**DEFAULTS, **(load_json(folder / "settings.json", {}) if folder else {})}
        self.devices = load_json(folder / "devices.json", {}) if folder else {}
        self.connected, self.pending, self.loop = set(), {}, None
        self.clip_state, self.copied = None, []  # последнее виденное состояние буфера обмена и скопированные файлы

    def guests(self):
        """Сообщает главному окну, кто сейчас подключён: оно не даст закрыть ZenTap и подключиться «по кругу»."""
        if self.on_guests:
            self.on_guests([{"address": ws.remote_address[0], "name": self.names[ws][0], "device": self.names[ws][1]} for ws in self.connected])

    def kick(self, device, forbid=False):
        """Хозяин отключает устройство. forbid — ещё и закрывает ему вход, пока ZenTap не перезапустят.

        shortcut: запрет держится в памяти и по номеру устройства, который устройство называет само;
        для чужих людей надёжнее сменить пароль — это отключает всех.
        """
        if forbid and device:
            self.blocked.add(device)
            if self.devices.pop(device, None) is not None and self.folder:
                save_json(self.folder / "devices.json", self.devices)
        for ws in list(self.connected):
            if self.names[ws][1] == device:
                asyncio.ensure_future(self._drop(ws))

    @staticmethod
    async def _drop(ws):
        try:
            await ws.send('"bye"')  # прямым текстом: телефон не всегда видит код закрытия и иначе подключился бы снова
        except ConnectionClosed:
            pass
        await ws.close(4003, "denied")

    async def tell(self, message):
        for ws in list(self.connected):
            try:
                await ws.send(json.dumps(message))
            except ConnectionClosed:
                pass

    async def allowed(self, ws, device, name, wait=60):
        """Пускать ли устройство. Знакомое — сразу; новое при включённом подтверждении ждёт ответа хозяина."""
        if device in self.blocked:
            return False
        # из интернета незнакомое устройство входит только после «Разрешить», что бы ни стояло в настройках
        if device in self.devices or not (self.settings["confirm"] or from_internet(ws.remote_address[0]) or ws.remote_address[1] in RELAYED):
            if device and device not in self.devices:
                self.remember(device, name)
            return True
        if not device:
            return False
        request = secrets.token_hex(4)
        answer = self.pending[request] = asyncio.get_running_loop().create_future()
        await ws.send('"wait"')
        await self.tell({"ask": request, "name": name})
        if self.on_ask:
            self.on_ask(request, name)
        try:
            ok = await asyncio.wait_for(answer, wait)
        except TimeoutError:
            ok = False
        del self.pending[request]
        await self.tell({"ask": None})  # вопрос решён: остальные убирают его с экрана
        if ok:
            self.remember(device, name)
        return ok

    def remember(self, device, name):
        self.devices[device] = name
        if self.folder:
            save_json(self.folder / "devices.json", self.devices)

    def answer(self, request, ok):
        future = self.pending.get(request)
        if future and not future.done():
            future.set_result(bool(ok))


access = Access()


class Owner:
    """Замечает, когда хозяин сам берётся за мышь или клавиатуру: в эти секунды управляющий вмешаться не может."""

    HOLD = 2.0  # сколько секунд после последнего движения хозяина чужие команды не выполняются

    def __init__(self):
        self.last = 0.0

    def touched(self, *event):
        if not event[-1]:  # последний признак — «событие послала программа»: свои же команды хозяином не считаем
            self.last = time.monotonic()

    def watch(self):
        from pynput import keyboard, mouse

        mouse.Listener(on_move=self.touched, on_click=self.touched, on_scroll=self.touched).start()
        if not MAC:
            # shortcut: на Mac слежение за клавиатурой требует ещё одного разрешения («Мониторинг ввода»),
            # поэтому там хозяина узнаём по мыши; добавить клавиатуру, если этого окажется мало
            keyboard.Listener(on_press=self.touched).start()

    @property
    def active(self):
        return time.monotonic() - self.last < self.HOLD


owner = Owner()


PATCH = b"P"  # первый байт кусочка экрана; дальше x, y, ширина, высота по 2 байта и JPEG


class Frames:
    """Готовит кадры. Изменилось немного — идёт только этот кусочек; движение — лёгкие кадры,
    чтобы картинка не вставала; экран замер — досылается чёткий."""

    LIGHT, STILL = (1280, 60), 0.25  # наименьшая ширина и качество лёгкого кадра; через сколько секунд покоя идёт чёткий

    def __init__(self, screen, quality, patches=False):
        self.screen, self.quality = screen, quality
        self.patches = patches  # устройства до 1.10 кусочков не понимают
        self.seen = self.sharp = None  # прошлый уменьшенный кадр; полный кадр, который ещё не показали чётко
        self.full = False  # на том конце сейчас чёткая картинка, в неё можно вклеивать кусочки
        self.changed = 0.0

    def next(self):
        """Следующее сообщение с картинкой или None, если показывать нечего. Вызывать из потока захвата."""
        image = self.screen.grab()
        if image is None:
            if self.sharp and time.monotonic() - self.changed >= self.STILL:
                return self._whole(self.sharp)
            return None
        self.changed = time.monotonic()
        width, light = self.LIGHT
        factor = max(1, image.width // width)
        small = image.reduce(factor) if factor > 1 else image
        seen, self.seen = self.seen, small
        if seen and seen.size == small.size:
            box = ImageChops.difference(seen, small).getbbox()
            if box is None and self.full:
                return None
            left, top, right, bottom = box or (0, 0, 0, 0)
            if (right - left) * (bottom - top) < small.width * small.height / 4:
                if not (self.full and self.patches):
                    return self._whole(image)
                # запас в точку по краям: уменьшение могло скрыть край изменения
                left, top = max(0, left - 1) * factor, max(0, top - 1) * factor
                right, bottom = min(image.width, (right + 1) * factor), min(image.height, (bottom + 1) * factor)
                return PATCH + struct.pack(">4H", left, top, right - left, bottom - top) + _jpeg(image.crop((left, top, right, bottom)), self.quality)
        if self.quality <= light:
            return self._whole(image)
        self.sharp, self.full = image, False
        return _jpeg(small, light)

    def _whole(self, image):
        self.sharp, self.full = None, True
        return _jpeg(image, self.quality)


async def _send_frames(ws, screen, ready, worker, quality):
    """Следующий кадр уходит только после ответа телефона, поэтому задержка не копится."""
    loop, frames = asyncio.get_running_loop(), Frames(screen, quality, "X-Patch" in ws.request.headers)
    while True:
        await ready.wait()
        if frame := await loop.run_in_executor(worker, frames.next):
            ready.clear()
            await ws.send(frame)
        else:
            await asyncio.sleep(1 / 60)


async def _send_cursor(ws, control):
    """Курсор идёт отдельно от кадров: он не ждёт, пока сожмётся картинка."""
    last, yielded = None, False
    while True:
        if owner.active != yielded:  # управляющий видит, что хозяин взял управление, и когда отпустил
            yielded = owner.active
            await ws.send('"owner"' if yielded else '"free"')
        cursor = control.cursor()
        if cursor != last:
            last = cursor
            await ws.send(json.dumps(cursor))
        await asyncio.sleep(1 / 30)


async def _send_screen(ws, screen, control, ready, worker, quality):
    try:
        await asyncio.gather(_send_cursor(ws, control), _send_frames(ws, screen, ready, worker, quality))
    except ConnectionClosed:
        pass
    except Exception:
        traceback.print_exc()
        await ws.close(1011, "screen capture failed")


async def _tell_when_allowed(ws, seconds=2):
    """Ждёт, пока хозяин даст разрешение на управление, и сообщает об этом: предупреждение на том конце гаснет."""
    while not input_allowed():
        await asyncio.sleep(seconds)
    await ws.send('"input-ok"')


SOUND = b"A"  # первый байт сообщения со звуком; кадр экрана (JPEG) начинается с 0xFF


async def _send_sound(ws, screen):
    """Пересылает звук компьютера, пока задачу не отменят."""
    # shortcut: звук идёт без сжатия, около 3 Мбит/с — для домашней сети; для интернета понадобится кодек Opus
    loop, queue = asyncio.get_running_loop(), asyncio.Queue(25)

    def keep(data):  # устройство не успевает — кусок пропадает, зато звук не отстаёт от картинки
        if not queue.full():
            queue.put_nowait(data)

    screen.on_audio = lambda data: loop.call_soon_threadsafe(keep, data)
    try:
        while True:
            await ws.send(SOUND + await queue.get())
    except ConnectionClosed:
        pass
    finally:
        screen.on_audio = None


async def _obey(ws, command, name, view_only, screen, control, ready, incoming, sending, sound, chatted):
    """Выполняет одну команду устройства; возвращает то, что помнится между командами."""
    if command["t"] == "ready":
        ready.set()
    elif command["t"] == "answer":
        access.answer(command["id"], command["ok"])
    elif command["t"] == "audio":  # слушать можно и в режиме «только просмотр»
        if sound:
            sound.cancel()
            sound = None
        if not hasattr(screen, "on_audio"):
            await ws.send('"no-audio"')  # этот компьютер не умеет снимать свой звук
        elif command.get("on"):
            sound = asyncio.create_task(_send_sound(ws, screen))
    elif command["t"] == "chat":  # переписываться можно и в режиме «только просмотр»
        # не чаще раза в секунду: каждое сообщение выводит окно хозяина вперёд
        if access.on_chat and time.monotonic() - chatted >= 1 and (text := str(command.get("s", "")).strip()[:500]):
            chatted = time.monotonic()
            access.on_chat(name, text)
    elif view_only:
        pass
    elif command["t"] == "clip":
        clipboard.write(str(command["s"])[:CLIP_LIMIT])
        access.clip_state = clipboard.state()  # своё же изменение обратно не рассылаем
    elif command["t"] == "file":
        if incoming:
            incoming.cancel()
        incoming = None
        incoming = Incoming(SAVE, command["name"], int(command["size"]))
    elif command["t"] == "data":
        incoming.feed(base64.b64decode(command["d"]))
    elif command["t"] == "fetch":
        if not sending or sending.done():  # вторая отправка вперемешку с первой испортила бы файл
            sending = asyncio.create_task(send_files(ws, access.copied))
    elif owner.active:
        control.release()  # хозяин главнее: пока он работает сам, чужие мышь и клавиатура не действуют
    else:
        control.handle(command)
    if incoming and incoming.left == 0:
        await ws.send(json.dumps({"saved": incoming.target.name}))
        incoming = None
    return incoming, sending, sound, chatted


async def client(ws):
    print("Телефон подключился:", ws.remote_address[0])
    loop = asyncio.get_running_loop()
    # Один поток на подключение: захват экрана Windows привязан к потоку.
    worker = ThreadPoolExecutor(1)
    screen = sender = control = incoming = sending = sound = granted = None
    chatted = 0.0  # когда это устройство последний раз писало в чат
    try:
        headers = ws.request.headers
        name = unquote(headers.get("X-Name", ""))[:40] or ws.remote_address[0]
        if not await access.allowed(ws, headers.get("X-Device", "")[:64], name):
            await ws.close(4003, "denied")
            return
        access.names[ws] = (name, headers.get("X-Device", "")[:64])
        access.connected.add(ws)
        access.guests()
        width, quality = QUALITY[access.settings["quality"]]
        view_only = access.settings["view_only"]
        screen = await loop.run_in_executor(worker, Screen, width)
        control = Input(screen.box, Mouse(), Keyboard())
        if view_only:
            await ws.send('"view-only"')
        elif access.copied:
            await ws.send(json.dumps({"files": [Path(path).name for path in access.copied]}))
        if not view_only and not input_allowed():
            # Без разрешения macOS молча выбрасывает нажатия; пусть телефон скажет об этом.
            await ws.send('"no-input"')
            granted = asyncio.create_task(_tell_when_allowed(ws))
        ready = asyncio.Event()
        ready.set()
        sender = asyncio.create_task(_send_screen(ws, screen, control, ready, worker, quality))
        async for message in ws:
            try:
                incoming, sending, sound, chatted = await _obey(ws, json.loads(message), name, view_only, screen, control, ready, incoming, sending, sound, chatted)
            except (KeyError, ValueError, TypeError, AttributeError):
                # команда, которой эта версия не знает, или испорченная: пропускаем, связь из-за неё не рвём
                traceback.print_exc()
    except ConnectionClosed:
        pass
    finally:
        if ws in access.connected:
            access.connected.discard(ws)
            access.guests()
        access.names.pop(ws, None)
        if control:
            control.release()
        if incoming:
            incoming.cancel()
        for task in (sender, sending, sound, granted):
            if task:
                task.cancel()
        if screen:
            worker.submit(screen.close)
        worker.shutdown(wait=False)
        print("Телефон отключился")


def check_token(token, clock=time.monotonic):
    """Проверка ключа при подключении. После 5 неверных попыток подряд вход закрывается:
    сначала на 5 минут, затем вдвое дольше, но не больше часа. Верный вход всё обнуляет."""
    # shortcut: пароль из 4 цифр при таком темпе перебирают в среднем за полтора месяца — годится для домашней сети, не для интернета
    expected = f"Bearer {token}".encode()
    seen = {}  # адрес → [неверных подряд, закрыто до, следующая пауза]: чужой адрес не закрывает вход хозяину

    def check(connection, request):
        # shortcut: с тысяч разных адресов пароль всё же переберут; из интернета незнакомое устройство и тогда ждёт «Разрешить»
        if len(seen) > 10_000:
            seen.clear()
        address = connection.remote_address[0]
        entry = seen.setdefault(address, [0, 0, 300])
        if clock() < entry[1]:
            return connection.respond(HTTPStatus.TOO_MANY_REQUESTS, "too many attempts\n")
        given = request.headers.get("Authorization", "").encode()
        if not hmac.compare_digest(given, expected):
            entry[0] += 1
            if entry[0] >= 5:
                entry[:] = 0, clock() + entry[2], min(entry[2] * 2, 3600)
            return connection.respond(HTTPStatus.UNAUTHORIZED, "unauthorized\n")
        del seen[address]

    return check


def new_password(folder, strong=False):
    """Создаёт и сохраняет новый пароль: лёгкий — 4 цифры, сложный — 6 цифр."""
    folder.mkdir(mode=0o700, exist_ok=True)
    length = 6 if strong else 4
    password = f"{secrets.randbelow(10**length):0{length}d}"
    _write_private(folder / "password", password.encode())
    return password


def set_password(folder, text):
    """Сохраняет пароль, придуманный хозяином: от 4 до 8 цифр. Иначе ValueError."""
    digits = "".join(c for c in text if not c.isspace())
    if not (digits.isdigit() and 4 <= len(digits) <= 8):
        raise ValueError(text)
    folder.mkdir(mode=0o700, exist_ok=True)
    _write_private(folder / "password", digits.encode())
    return digits


def show_password(password):
    """Пароль так, как его удобно читать: «1234», «123 456»; пароли прежних версий — «ABCD-2345»."""
    if password.isdigit():
        return password if len(password) <= 4 else f"{password[:3]} {password[3:]}"
    return "-".join(password[i:i + 4] for i in range(0, len(password), 4))


def _write_private(path, data):
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(data)


def proof(password, fingerprint):
    """Ключ доступа, который телефон считает из пароля.

    Привязан к сертификату компьютера: подставной компьютер получит ключ, бесполезный
    для настоящего, а подобрать по нему пароль мешает медленная функция.
    """
    return hashlib.pbkdf2_hmac("sha256", password.encode(), fingerprint.encode(), 200_000).hex()


def computer_id(address):
    """Адрес в сети, записанный коротким числом: ID прежних версий и «ID через интернет».

    6 цифр для домашних сетей 192.168.x.x, 8 цифр для 10.x.x.x и 172.16–31.x.x;
    для остальных адресов (например, VPN) — адрес целиком, 10 цифр.
    """
    a, b, c, d = ipaddress.IPv4Address(address).packed
    if (a, b) == (192, 168):
        return 100_000 + c * 256 + d
    if a == 10:
        return 10_000_000 + b * 65536 + c * 256 + d
    if a == 172 and 16 <= b <= 31:
        return 30_000_000 + (b - 16) * 65536 + c * 256 + d
    number = int(ipaddress.IPv4Address(address))
    # короче 10 цифр такой ID спутали бы с домашним или постоянным, поэтому сдвигаем его за пределы адресов
    return number if number >= 10**9 else number + 2**32


def permanent_id(fingerprint):
    """Постоянный ID компьютера, 9 цифр. Получается из его сертификата, поэтому не меняется вместе с сетью."""
    return 100_000_000 + int(fingerprint[:12], 16) % 900_000_000


def new_id(folder):
    """Выдаёт компьютеру новый ID вместе с новым сертификатом: прежний ID и сохранённые входы больше не действуют."""
    (folder / "identity.pem").unlink(missing_ok=True)
    return permanent_id(credentials(folder)[2])


def neighbours(own):
    """Адреса, где искать компьютер: соседи по каждой домашней сети этого."""
    # shortcut: в сетях крупнее 254 адресов видны только ближайшие; для офисов понадобится объявление по Bonjour
    networks = dict.fromkeys(ipaddress.ip_network(f"{a}/24", strict=False) for a in own if any(ipaddress.ip_address(a) in home for home in HOME))
    return [str(host) for network in networks for host in network.hosts()]


async def find(number, hosts=None):
    """Адрес компьютера с этим постоянным ID в домашней сети или None."""
    loop = asyncio.get_running_loop()
    hosts = hosts or neighbours(await loop.run_in_executor(None, addresses))
    trust_any = ssl._create_unverified_context()  # здесь только узнаём сертификат, ничего не отправляя
    turn = asyncio.Semaphore(100)  # система разрешает программе около 250 соединений сразу

    async def ask(host):
        async with turn:
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection(host, PORT), 1.5)
            except (OSError, TimeoutError):
                return None
            try:
                await asyncio.wait_for(writer.start_tls(trust_any), 6)
                certificate = writer.get_extra_info("ssl_object").getpeercert(True)
            except (OSError, TimeoutError):
                return None
            finally:
                writer.close()
        return host if permanent_id(hashlib.sha256(certificate).hexdigest()) == number else None

    tasks = [asyncio.create_task(ask(host)) for host in hosts]
    try:
        for answer in asyncio.as_completed(tasks):
            if host := await answer:
                return host
    finally:
        for task in tasks:
            task.cancel()
    return None


def id_endpoint(text):
    """Куда подключаться по ID: (адрес, порт). 7 цифр — компьютер за посредником."""
    digits = "".join(c for c in text if c.isdigit())
    if RELAY and len(digits) == 7 and 0 <= int(digits) - 1_000_000 < 65536:
        return RELAY, int(digits) - 1_000_000
    return id_address(text), PORT


def internet_id(folder, found):
    """ID, по которому компьютер виден из интернета: через посредника или Tailscale; None — никак."""
    try:
        return 1_000_000 + int((folder / "relay").read_text())
    except (OSError, ValueError):
        far = public_address() or far_address(found)
        return computer_id(far) if far else None


_public = {"at": 0.0, "address": None}


def public_address():
    """Адрес этого компьютера в интернете или None. Не ждёт: спрашивает в фоне, не чаще раза в 10 минут."""
    def ask():
        found = None
        # По http: у Python на Mac нет своих сертификатов; соврать тут можно только про наш же адрес.
        for url in ("http://checkip.amazonaws.com", "http://api.ipify.org"):
            try:
                ip = ipaddress.ip_address(urlopen(url, timeout=6).read(64).decode().strip())
            except (OSError, ValueError):
                continue
            if ip.version == 4 and ip.is_global and ip not in FAR:
                found = str(ip)
            break
        else:
            return  # никто не ответил: прежний адрес остаётся
        _public["address"] = found

    if time.monotonic() - _public["at"] > 600 or not _public["at"]:
        _public["at"] = time.monotonic()
        threading.Thread(target=ask, daemon=True).start()
    return _public["address"]


async def relay_link(folder, address, control=relay.CONTROL, local=PORT):
    """Держит связь с посредником и приводит через него гостей к этому компьютеру."""
    key_file, port_file = folder / "relay-key", folder / "relay"
    if not key_file.exists():
        _write_private(key_file, secrets.token_hex(16).encode())
    key = key_file.read_text()

    async def bridge(token):
        try:
            far_reader, far_writer = await asyncio.open_connection(address, control)
            far_writer.write(f"DATA {token}\n".encode())
        except OSError:
            return
        near = socket.socket()
        near.bind(("127.0.0.1", 0))
        mine = near.getsockname()[1]
        RELAYED.add(mine)  # до подключения: приём должен знать, что гость из интернета, с первого байта
        try:
            near.setblocking(False)
            await asyncio.get_running_loop().sock_connect(near, ("127.0.0.1", local))
            near_reader, near_writer = await asyncio.open_connection(sock=near)
            await asyncio.gather(relay.pipe(far_reader, near_writer), relay.pipe(near_reader, far_writer))
        except OSError:
            near.close()
        finally:
            far_writer.close()
            RELAYED.discard(mine)

    bridges = set()  # ссылки хранятся, иначе задачи соберёт сборщик мусора
    while True:
        port_file.unlink(missing_ok=True)
        try:
            reader, writer = await asyncio.open_connection(address, control)
            writer.write(f"HELLO {key}\n".encode())
            while True:
                try:
                    line = await asyncio.wait_for(reader.readline(), 25)
                except TimeoutError:
                    writer.write(b"PING\n")
                    await writer.drain()
                    continue
                word, _, value = line.decode().strip().partition(" ")
                if word == "PORT":
                    port_file.write_text(value)
                elif word == "OPEN":
                    task = asyncio.create_task(bridge(value))
                    bridges.add(task)
                    task.add_done_callback(bridges.discard)
                else:
                    break
        except OSError:
            pass
        finally:
            port_file.unlink(missing_ok=True)
        await asyncio.sleep(5)


def id_address(text):
    """Адрес компьютера по его ID; ValueError, если это не ID."""
    digits = "".join(c for c in text if c.isdigit())
    number = int(digits or 0)
    if len(digits) == 6 and 0 <= number - 100_000 < 65536:
        return f"192.168.{(number - 100_000) >> 8}.{(number - 100_000) & 255}"
    if len(digits) == 8 and 0 <= number - 10_000_000 < 2**24:
        return str(ipaddress.IPv4Address((10 << 24) + number - 10_000_000))
    if len(digits) == 8 and 0 <= number - 30_000_000 < 16 * 65536:
        return str(ipaddress.IPv4Address((172 << 24) + (16 << 16) + number - 30_000_000))
    if len(digits) == 10 and number < 2**32:
        return str(ipaddress.IPv4Address(number))
    if len(digits) == 10 and number - 2**32 < 10**9:
        return str(ipaddress.IPv4Address(number - 2**32))
    raise ValueError(text)


def show_id(number):
    """ID так, как его удобно читать: «123 456», «1234 5678» или «3 232 235 813»."""
    text = str(number)
    return {6: f"{text[:3]} {text[3:]}", 8: f"{text[:4]} {text[4:]}"}.get(len(text), f"{number:,}".replace(",", " "))


def credentials(folder):
    """Возвращает (ключ доступа, TLS, отпечаток сертификата, пароль); при первом запуске создаёт их."""
    folder.mkdir(mode=0o700, exist_ok=True)
    identity, password_file = folder / "identity.pem", folder / "password"
    if not identity.exists():
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "ZenTap")])
        now = datetime.datetime.now(datetime.timezone.utc)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .sign(key, hashes.SHA256())
        )
        pem = serialization.Encoding.PEM
        private = key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        _write_private(identity, private + cert.public_bytes(pem))
    if not password_file.exists():
        new_password(folder)

    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.load_cert_chain(identity)
    cert = x509.load_pem_x509_certificate(identity.read_bytes())
    fingerprint = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    password = password_file.read_text()
    return proof(password, fingerprint), tls, fingerprint, password


def pick_address(candidates):
    """Адрес в домашней сети из списка адресов компьютера; если такого нет — первый из списка."""
    def home(address):
        ip = ipaddress.ip_address(address)
        # 198.18.x.x формально «частный», но это адреса VPN: по ним телефон компьютер не найдёт
        return ip.is_private and not ip.is_loopback and not ip.is_link_local and ip not in ipaddress.ip_network("198.18.0.0/15")

    return next((a for a in candidates if home(a)), candidates[0])


HOME = [ipaddress.ip_network(n) for n in ("192.168.0.0/16", "10.0.0.0/8", "172.16.0.0/12")]
FAR = ipaddress.ip_network("100.64.0.0/10")  # адреса Tailscale: по ним компьютер виден из любой сети


def from_internet(address):
    """Пришло ли подключение не из домашней сети: через Tailscale или с настоящего адреса в интернете."""
    try:
        ip = ipaddress.ip_address(address)
    except (TypeError, ValueError):
        return False
    return ip in FAR or ip.is_global


def addresses():
    """Все адреса этого компьютера; первым — тот, через который он выходит в сеть."""
    candidates = []
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # пакеты не отправляются, только выбирается сетевой интерфейс
            candidates.append(s.getsockname()[0])
    except OSError:  # сети сейчас нет: ZenTap всё равно должен открыться
        pass
    # При включённом VPN выбранный интерфейс — туннель, поэтому добавляем остальные адреса компьютера
    try:
        if MAC:
            lines = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=5).stdout.splitlines()
            found = [line.split() for line in lines if line.strip().startswith("inet ")]
            # «-->» — туннель VPN: по его адресу соседи компьютер не найдут, кроме Tailscale
            tunnels = {words[1] for words in found if "-->" in words and ipaddress.ip_address(words[1]) not in FAR}
            candidates = [a for a in [*candidates, *(words[1] for words in found)] if a not in tunnels]
        else:
            candidates += socket.gethostbyname_ex(socket.gethostname())[2]
    except (OSError, subprocess.SubprocessError):
        pass
    return candidates or ["127.0.0.1"]


def lan_address():
    return pick_address(addresses())


def far_address(candidates):
    """Адрес Tailscale из списка адресов компьютера или None: по нему подключаются через интернет."""
    return next((a for a in candidates if ipaddress.ip_address(a) in FAR), None)


def ask_mac_permissions():
    import Quartz
    from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt

    missing = []
    if not Quartz.CGRequestScreenCaptureAccess():
        missing.append("Запись экрана")
    if not AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: True}):
        missing.append("Универсальный доступ")
    if missing:
        print("\n⚠️  Системные настройки → Конфиденциальность и безопасность.")
        print("   Включите приложение, из которого запущен ZenTap (обычно «Терминал»), в разделах:", ", ".join(missing))
        print("   Затем полностью закройте его и запустите ZenTap снова.\n")


async def main(on_ask=None, on_guests=None, on_chat=None):
    global access
    if MAC:
        ask_mac_permissions()
    access = Access(DATA, on_ask)
    access.on_guests, access.on_chat = on_guests, on_chat
    owner.watch()
    access.loop = asyncio.get_running_loop()
    token, tls, fingerprint, password = credentials(DATA)
    address = sys.argv[1] if len(sys.argv) > 1 else lan_address()
    number = show_id(permanent_id(fingerprint))
    link = f"zentap://{address}:{PORT}?" + urlencode({"name": socket.gethostname().removesuffix(".local"), "token": token, "fp": fingerprint})
    async with serve(client, "0.0.0.0", PORT, ssl=tls, process_request=check_token(token), max_size=512 * 1024, compression=None):
        sharing = asyncio.create_task(share_clipboard())  # ссылка хранится, иначе задачу соберёт сборщик мусора
        far = asyncio.create_task(relay_link(DATA, RELAY)) if RELAY else None  # noqa: F841 — ссылка хранится
        code = qrcode.QRCode(border=2, error_correction=qrcode.constants.ERROR_CORRECT_L)
        code.add_data(link)
        code.print_ascii(invert=True)
        print("Введите в ZenTap на iPhone (или наведите камеру на код):\n")
        print(f"    ID:      {number}")
        print(f"    Пароль:  {show_password(password)}\n")
        print("Никому их не показывайте: они дают полный доступ к компьютеру.")
        print("Остановить: Ctrl+C")
        await asyncio.gather(sharing, asyncio.Future())


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
