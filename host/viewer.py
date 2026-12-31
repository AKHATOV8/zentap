"""Подключение к другому компьютеру с ZenTap: принимает кадры, отправляет команды."""
import asyncio
import base64
import collections
import hashlib
import ipaddress
import json
import socket
import ssl
import sys
import threading
from pathlib import Path
from urllib.parse import quote

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

import far
import sound
import zentap


address_of = zentap.id_address


# Клавиши без буквы: название в Tk -> команда компьютеру
SPECIAL_KEYS = {
    "Return": "enter", "KP_Enter": "enter", "BackSpace": "backspace", "Tab": "tab", "Escape": "esc",
    "Up": "up", "Down": "down", "Left": "left", "Right": "right",
    "Delete": "delete", "Home": "home", "End": "end", "Prior": "pageup", "Next": "pagedown",
}
SHORTCUTS = {"c": "copy", "v": "paste", "x": "cut", "z": "undo", "a": "all"}
# То же при русской раскладке, где название клавиши уже не латинская буква
_WINDOWS_CODES = {67: "c", 86: "v", 88: "x", 90: "z", 65: "a"}
_CYRILLIC = {"Cyrillic_es": "c", "Cyrillic_em": "v", "Cyrillic_che": "x", "Cyrillic_ya": "z", "Cyrillic_ef": "a"}


def key_command(keysym, char, state, keycode, mac=sys.platform == "darwin"):
    """Переводит нажатие клавиши в окне управления в команду; None — отправлять нечего.

    ⌘C на Mac и Ctrl+C на Windows превращаются в «копировать», и удалённый компьютер
    нажимает своё сочетание — так привычные клавиши работают между разными системами.
    """
    # shortcut: остальные сочетания (Alt+Tab, ⌘Q, F-клавиши) не передаются; когда понадобятся — передавать нажатие и отпускание каждой клавиши
    if state & (0x8 if mac else 0x4):
        letter = keysym.lower() if len(keysym) == 1 else _CYRILLIC.get(keysym) or (None if mac else _WINDOWS_CODES.get(keycode))
        name = SHORTCUTS.get(letter)
        return {"t": "key", "k": name} if name else None
    if keysym in SPECIAL_KEYS:
        return {"t": "key", "k": SPECIAL_KEYS[keysym]}
    if char and char.isprintable():
        return {"t": "text", "s": char}
    return None


def impossible(address, guests, own=None):
    """Почему к этому адресу подключаться нельзя (словами) или None, если можно.

    guests — адреса устройств, которые сейчас управляют этим компьютером; own — его собственные адреса.
    """
    if address in (*(own or [zentap.lan_address()]), "127.0.0.1"):
        return "Такое соединение невозможно: это ID этого же компьютера."
    if address in guests:
        return "Такое соединение невозможно: тот компьютер сейчас сам управляет этим. Подключение по кругу зациклило бы экран."
    return None


class Impossible(Exception):
    """Подключаться туда нельзя; текст — причина словами."""


class Session(threading.Thread):
    """Связь с удалённым компьютером в отдельном потоке.

    frame — последний кадр (JPEG) или None; после завершения error — причина словами.
    Войти можно паролем или ключом token, сохранённым с прошлого раза.
    """

    def __init__(self, computer_id, password="", token=None, folder=zentap.DATA, fingerprint=None):
        super().__init__(daemon=True)
        digits = "".join(c for c in computer_id if c.isdigit())
        self.permanent = len(digits) == 9  # адрес такого компьютера ищем в сети, остальные ID — сам адрес
        self.address, self.port = (None if self.permanent else zentap.id_address(computer_id)), zentap.PORT
        self.number = int(digits)
        self.road = None  # дорога через интернет, если идём по ней
        self.guests = []  # адреса тех, кто управляет этим компьютером: к ним подключаться нельзя
        self.password = "".join(c for c in password.upper() if c.isalnum())
        self.token, self.folder = token, folder
        self.fingerprint = fingerprint  # отпечаток компьютера, которому принадлежит сохранённый ключ
        self.frame = self.error = self.ask = self._ws = self._loop = None
        self.connected = self.waiting = self.input_blocked = self.view_only = self.refused = False
        self.kicked = False  # хозяин того компьютера сам отключил нас
        self.owner_busy = False  # хозяин того компьютера сейчас сам работает мышью: наши команды не действуют
        self.patches = collections.deque()  # кусочки экрана, которые окно ещё не вклеило
        self.chat = []  # сообщения хозяина, которые окно ещё не показало
        self.clip = None  # текст, скопированный на том компьютере и ещё не положенный в наш буфер обмена
        self.remote_files = []  # имена файлов, скопированных на том компьютере
        self.note = ""  # что происходит с файлами, словами для человека
        self._player = None  # есть — звук того компьютера играет здесь
        self._incoming = None

    def run(self):
        try:
            asyncio.run(self._run())
            self.error = "Соединение закрыто."
        except InvalidStatus as refused:
            self.refused = refused.response.status_code == 401
            self.error = {
                401: "Неверный пароль.",
                429: "Слишком много неверных попыток. Тот компьютер на время закрыл вход: попробуйте позже.",
            }.get(refused.response.status_code, "Компьютер отклонил подключение.")
        except Impossible as reason:
            self.error = str(reason)
        except PermissionError:
            self.error = "Подключение не разрешили на том компьютере."
        except ConnectionClosed as closed:
            failed = closed.rcvd and closed.rcvd.code == 1011
            if closed.rcvd and closed.rcvd.code == 4003:
                self.error = "Хозяин того компьютера отключил вас." if self.kicked or self.connected else "Подключение не разрешили на том компьютере."
                return
            self.error = "Тот компьютер не смог показать экран. Возможно, он спит или заблокирован, либо ZenTap на нём не разрешена «Запись экрана»." if failed else "Связь оборвалась."
        except ssl.SSLError:
            self.error = "Ответил другой компьютер, не тот, чей это ID. Подключение отменено."
        except (OSError, TimeoutError):
            self.error = "Компьютер с таким ID не отвечает. Проверьте ID, что ZenTap на нём запущен и что у обоих компьютеров есть интернет."
        except Exception as error:  # поток не должен умирать молча
            self.error = f"Соединение прервано: {error}"
        if self._incoming:
            self._incoming.cancel()
        if self._player:
            self._player.close()
            self._player = None

    async def _run(self):
        try:
            await self._talk()
        finally:
            if self.road:
                self.road.close()

    async def _talk(self):
        self._loop = asyncio.get_running_loop()
        if self.permanent:
            self.address = await zentap.find(self.number)
            if not self.address:  # дома нет — идём через интернет
                self.road = await far.reach(self.number, zentap.permanent_id, zentap.home_addresses())
                if not self.road:
                    raise OSError("компьютер не отозвался")
                self.address, self.port = "127.0.0.1", self.road.port
            if not self.road and (reason := impossible(self.address, self.guests)):
                raise Impossible(reason)
        target = (self.address, self.port)
        pem = await self._loop.run_in_executor(None, lambda: ssl.get_server_certificate(target, timeout=6))
        fingerprint = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()
        # Доверяем только этому сертификату, поэтому ключ из пароля не уйдёт подставному компьютеру.
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        tls.check_hostname = False
        tls.verify_flags &= ~ssl.VERIFY_X509_STRICT  # сертификат самоподписанный
        tls.load_verify_locations(cadata=pem)
        if self.token and fingerprint != self.fingerprint:
            raise ssl.SSLError("по этому адресу отвечает другой компьютер")  # сохранённый ключ чужому не отдаём
        self.fingerprint = fingerprint
        if self.port == zentap.PORT and not zentap.from_internet(self.address):
            self.number = zentap.permanent_id(fingerprint)  # вошли по прежнему ID — запоминаем постоянный
        self.token = self.token or zentap.proof(self.password, fingerprint)
        headers = {
            "Authorization": f"Bearer {self.token}",
            "X-Device": zentap.device_id(self.folder),
            "X-Patch": "1",  # умеем вклеивать кусочки экрана
            "X-Name": quote(socket.gethostname().removesuffix(".local")),
        }
        url = f"wss://{self.address}:{self.port}"
        async with connect(url, ssl=tls, additional_headers=headers, max_size=None, compression=None, open_timeout=8) as ws:
            self._ws = ws
            async for message in ws:
                if isinstance(message, bytes) and message[:1] == zentap.SOUND:
                    if self._player:
                        self._player.play(message[1:])
                elif isinstance(message, bytes) and message[:1] == zentap.PATCH:
                    self.patches.append(message)
                    await ws.send('{"t":"ready"}')
                elif isinstance(message, bytes):
                    self.patches.clear()  # новый кадр уже содержит их
                    self.frame, self.connected, self.waiting = message, True, False
                    await ws.send('{"t":"ready"}')
                elif message == '"wait"':
                    self.waiting = True
                elif message == '"no-input"':
                    self.input_blocked = True
                elif message == '"bye"':
                    self.kicked = True
                elif message in ('"owner"', '"free"'):
                    self.owner_busy = message == '"owner"'
                elif message == '"input-ok"':
                    self.input_blocked = False
                elif message == '"view-only"':
                    self.view_only = True
                elif message == '"no-audio"':
                    self.listen(False)
                    self.note = "Тот компьютер пока не умеет передавать звук."
                elif message.startswith("{"):
                    self._hear(json.loads(message))
            if ws.close_code == 4003:
                raise PermissionError

    def _hear(self, message):
        if "ask" in message:
            self.ask = (message["ask"], message.get("name", "")) if message["ask"] else None
        elif "chat" in message:
            self.chat.append(str(message["chat"]))
        elif "clip" in message:
            self.clip = message["clip"]
        elif "files" in message:
            self.remote_files = message["files"]
        elif "saved" in message:
            self.note = f"«{message['saved']}» сохранён на том компьютере: Загрузки → ZenTap"
        elif "file" in message:
            if self._incoming:
                self._incoming.cancel()
            self._incoming = zentap.Incoming(zentap.SAVE, message["file"]["name"], int(message["file"]["size"]))
            self.note = f"Получаю «{self._incoming.target.name}»…"
        elif "data" in message and self._incoming:
            self._incoming.feed(base64.b64decode(message["data"]))
        if self._incoming and self._incoming.left == 0:
            self.note = f"«{self._incoming.target.name}» сохранён: Загрузки → ZenTap"
            self._incoming = None

    @property
    def listening(self):
        return self._player is not None

    def listen(self, on):
        """Включает и выключает звук того компьютера."""
        if on == self.listening:
            return
        if not sound.available:
            self.note = "На этом компьютере звук воспроизвести нечем."
            return
        player, self._player = self._player, sound.Player() if on else None
        if player:
            player.close()
        self.send({"t": "audio", "on": on})

    def say(self, text):
        """Сообщение хозяину того компьютера."""
        self.send({"t": "chat", "s": text})

    def upload(self, path):
        """Отправляет файл на тот компьютер; ход виден в note."""
        if self._ws and self.is_alive():
            self.send_coroutine(self._upload(Path(path)))

    async def _upload(self, path):
        try:
            size = left = path.stat().st_size
            await self._ws.send(json.dumps({"t": "file", "name": path.name, "size": size}))
            with open(path, "rb") as file:
                while left and (chunk := file.read(min(zentap.CHUNK, left))):
                    left -= len(chunk)
                    await self._ws.send(json.dumps({"t": "data", "d": base64.b64encode(chunk).decode()}))
                    self.note = f"Отправляю «{path.name}»: {100 - left * 100 // size}%"
        except OSError as error:
            self.note = f"Не удалось прочитать «{path.name}»: {error.strerror}"
        except Exception:
            pass  # соединение закрывается; причину покажет run()

    def answer(self, ok):
        """Ответ на вопрос того компьютера, пускать ли новое устройство."""
        if self.ask:
            self.send({"t": "answer", "id": self.ask[0], "ok": ok})
            self.ask = None

    def send(self, command):
        if self._ws and self.is_alive():
            self.send_coroutine(self._send(command))

    async def _send(self, command):
        try:
            await self._ws.send(json.dumps(command))
        except Exception:
            pass  # соединение уже закрывается; причину покажет run()

    def close(self):
        if self._ws and self.is_alive():
            self.send_coroutine(self._ws.close())

    def send_coroutine(self, coroutine):
        try:
            asyncio.run_coroutine_threadsafe(coroutine, self._loop)
        except RuntimeError:  # соединение завершилось мгновение назад
            coroutine.close()
