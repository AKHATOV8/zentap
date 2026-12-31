"""Прямая связь через интернет без своего сервера и без настройки роутера.

Компьютер и гость узнают свои внешние адреса (STUN), передают их друг другу зашифрованными через
бесплатные публичные доски сообщений (MQTT) и одновременно шлют друг другу пакеты: каждый роутер
принимает это за ответ на свой запрос и пропускает. Дальше доска не нужна: по найденной дороге идёт
QUIC, а внутри него — то же защищённое соединение ZenTap, что и дома.
"""
import asyncio
import base64
import hashlib
import json
import os
import secrets
import socket
import ssl
import struct
import time
import traceback

from aioquic.asyncio.protocol import QuicConnectionProtocol
from aioquic.asyncio.server import QuicServer
from aioquic.quic.configuration import QuicConfiguration
from aioquic.quic.connection import QuicConnection
from cryptography import x509
from cryptography.exceptions import InvalidSignature, InvalidTag
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# Досок несколько: молчит одна — работает другая. Содержимое им не прочесть, оно зашифровано.
BOARDS = [("broker.emqx.io", 8883), ("broker.hivemq.com", 8883), ("test.mosquitto.org", 8883)]
STUN = [("stun.miwifi.com", 3478), ("stun.cloudflare.com", 3478), ("stun.chat.bilibili.com", 3478), ("stun.l.google.com", 19302)]
ALPN = ["zentap"]
MAGIC = 0x2112A442
KNOCK = b"\0zentap"  # «стук»: первый байт отличает его от пакетов QUIC
BUFFER = 128 * 1024  # больше этого в очереди на отправку не держим


# ---------- доска сообщений ----------

def _packet(kind, body):
    size, head = len(body), bytearray([kind])
    while True:
        size, digit = divmod(size, 128)
        head.append(digit | (0x80 if size else 0))
        if not size:
            return bytes(head) + body


def _text(value):
    return struct.pack(">H", len(value)) + value.encode()


class Board:
    """Связь сразу со всеми досками: слушает свою тему и кладёт записки в чужие."""

    def __init__(self, topic, heard):
        self.topic, self.heard = topic, heard  # heard(dict) — пришла записка
        self.writers, self.ready = set(), asyncio.Event()
        self.tasks = [asyncio.create_task(self._keep(*board)) for board in BOARDS]

    async def _keep(self, host, port):
        pause = 2
        while True:
            writer = None
            try:
                # Сертификат доски не проверяем: записки зашифрованы и подписаны, доске мы не доверяем
                reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port, ssl=ssl._create_unverified_context()), 10)
                writer.write(_packet(0x10, _text("MQTT") + bytes([4, 2]) + struct.pack(">H", 60) + _text("zt" + secrets.token_hex(8))))
                writer.write(_packet(0x82, b"\0\1" + _text(self.topic) + b"\0"))
                pinger = asyncio.create_task(self._ping(writer))
                try:
                    while True:
                        kind, body = await asyncio.wait_for(self._read(reader), 90)
                        if kind >> 4 == 9:  # подписка принята
                            self.writers.add(writer)
                            self.ready.set()
                            pause = 2
                        elif kind >> 4 == 3:
                            size = struct.unpack(">H", body[:2])[0]
                            self._hear(body[2 + size:])
                finally:
                    pinger.cancel()
            except (OSError, EOFError, TimeoutError, struct.error):
                pass
            finally:
                if writer:
                    self.writers.discard(writer)
                    writer.close()
            await asyncio.sleep(pause)
            pause = min(pause * 2, 60)

    @staticmethod
    async def _ping(writer):
        while True:
            await asyncio.sleep(40)
            writer.write(b"\xc0\0")

    @staticmethod
    async def _read(reader):
        kind, size, shift = (await reader.readexactly(1))[0], 0, 0
        while True:
            digit = (await reader.readexactly(1))[0]
            size |= (digit & 127) << shift
            shift += 7
            if digit < 128:
                break
        if size > 8192:
            raise EOFError("слишком длинная записка")
        return kind, await reader.readexactly(size)

    def _hear(self, body):
        try:
            self.heard(json.loads(body))
        except (ValueError, KeyError, TypeError, AttributeError, InvalidTag, InvalidSignature):
            pass  # чужая или испорченная записка

    def put(self, topic, note):
        for writer in self.writers:
            writer.write(_packet(0x30, _text(topic) + json.dumps(note).encode()))

    def close(self):
        for task in self.tasks:
            task.cancel()


def topic_of(number):
    return "zentap/1/" + hashlib.sha256(f"zentap-id:{number}".encode()).hexdigest()[:32]


# ---------- шифрование записок ----------

def _b64(data):
    return base64.b64encode(data).decode()


def _point(key):
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _shared(mine, theirs, room):
    secret = mine.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs))
    return AESGCM(HKDF(hashes.SHA256(), 32, room.encode(), b"zentap far").derive(secret))


def _seal(cipher, addresses, who):
    nonce = os.urandom(12)
    return _b64(nonce + cipher.encrypt(nonce, json.dumps(addresses).encode(), who))


def _open(cipher, text, who):
    data = base64.b64decode(text)
    found = json.loads(cipher.decrypt(data[:12], data[12:], who))
    return [(str(socket.inet_ntoa(socket.inet_aton(ip))), int(port)) for ip, port in found[:6]]


# ---------- дорога сквозь роутеры ----------

class _Knocker:
    """Сокет, который, кроме QUIC, умеет узнать свой внешний адрес и стучаться к собеседнику."""

    PATIENCE = 3  # сколько секунд ждать внешний адрес

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.asked, self.outside, self.peer = set(), None, None

    def datagram_received(self, data, addr):
        if data == KNOCK:
            self.knocked(addr)
        elif len(data) >= 20 and data[4:8] == struct.pack(">I", MAGIC) and data[8:20] in self.asked:
            self._stun_answer(data)
        else:
            super().datagram_received(data, addr)

    def _stun_answer(self, data):
        at = 20
        while at + 4 <= len(data):
            kind, size = struct.unpack(">HH", data[at:at + 4])
            value = data[at + 4:at + 4 + size]
            if kind == 0x20 and size == 8 and self.outside and not self.outside.done():
                port = struct.unpack(">H", value[2:4])[0] ^ MAGIC >> 16
                self.outside.set_result((socket.inet_ntoa(struct.pack(">I", struct.unpack(">I", value[4:])[0] ^ MAGIC)), port))
            at += 4 + size + -size % 4

    async def addresses(self, near=()):
        """Все адреса, по которым нас может быть видно: внешний и домашние."""
        loop = asyncio.get_running_loop()
        self.outside, self.asked = loop.create_future(), set()
        found = [(address, self._transport.get_extra_info("sockname")[1]) for address in near]

        async def ask(host, port):
            try:
                target = (await loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM))[0][4]
            except OSError:
                return
            for _ in range(4):
                request = os.urandom(12)
                self.asked.add(request)
                self._transport.sendto(struct.pack(">HHI", 1, 0, MAGIC) + request, target)
                await asyncio.sleep(0.6)

        asking = [asyncio.create_task(ask(*server)) for server in STUN]
        try:
            found.insert(0, await asyncio.wait_for(self.outside, self.PATIENCE))
        except TimeoutError:
            pass  # внешнего адреса нет — остаются домашние
        for task in asking:
            task.cancel()
        return found

    async def knock(self, targets, seconds=8):
        end = time.monotonic() + seconds
        while time.monotonic() < end and not (self.peer and self.peer.done()):
            for target in targets:
                self._transport.sendto(KNOCK, target)
            await asyncio.sleep(0.15)


class _Door(_Knocker, QuicServer):
    """Сторона компьютера: одна на всех гостей."""

    until = 0.0  # до какого времени отвечаем на стук: просто так порт себя не выдаёт

    def knocked(self, addr):
        if time.monotonic() < self.until:
            self._transport.sendto(KNOCK, addr)


class _Guest(_Knocker, QuicConnectionProtocol):
    def knocked(self, addr):
        if self.peer and not self.peer.done():
            self.peer.set_result(addr)


async def _pour(reader, writer, room=None):
    """Переливает байты; room() — сколько ещё не ушло по QUIC: у него нет своего тормоза."""
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
            while room and room() > BUFFER:
                await asyncio.sleep(0.005)
    except (OSError, EOFError):
        pass
    finally:
        try:
            writer.write_eof()
        except (OSError, RuntimeError, AssertionError):
            pass


def _unsent(writer):
    # shortcut: очередь потока aioquic наружу не показывает, читаем её внутреннее поле; версия библиотеки закреплена
    streams, number = writer.transport._protocol._quic._streams, writer.transport.stream_id
    # отправленное, но не подтверждённое не считаем: на дальней дороге его много, и поток упирался бы в этот предел
    return lambda: streams[number].sender._buffer_stop - streams[number].sender.highest_offset if number in streams else 0


async def _bridge(far_reader, far_writer, near_reader, near_writer):
    try:
        done, rest = await asyncio.wait(
            [asyncio.create_task(_pour(far_reader, near_writer)), asyncio.create_task(_pour(near_reader, far_writer, _unsent(far_writer)))],
            return_when=asyncio.FIRST_COMPLETED)
        for task in rest:
            task.cancel()
    finally:
        near_writer.close()
        try:
            far_writer.close()
        except (OSError, RuntimeError, AssertionError):
            pass


def _quic(client):
    return QuicConfiguration(is_client=client, alpn_protocols=ALPN, idle_timeout=45, max_data=8 << 20, max_stream_data=4 << 20,
                             verify_mode=ssl.CERT_NONE)  # подлинность проверяет соединение ZenTap внутри: там сертификат закреплён


async def welcome(identity, number, port, relayed, near=lambda: []):
    """Ждёт гостей из интернета и приводит их к приёму подключений на этом компьютере. Работает, пока не отменят.

    relayed — множество локальных портов, по которым приём узнаёт гостей из интернета; near() — домашние адреса.
    """
    loop = asyncio.get_running_loop()
    pem = identity.read_bytes()
    key = serialization.load_pem_private_key(pem, None)
    certificate = x509.load_pem_x509_certificate(pem).public_bytes(serialization.Encoding.DER)
    tasks, rooms, recent = set(), {}, []

    def spawn(work):
        task = asyncio.create_task(work)
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def guest(reader, writer):
        mouth = socket.socket()
        mouth.bind(("127.0.0.1", 0))
        mark = mouth.getsockname()[1]
        relayed.add(mark)  # до подключения: приём должен знать, что гость из интернета, с первого байта
        try:
            mouth.setblocking(False)
            await loop.sock_connect(mouth, ("127.0.0.1", port))
            await _bridge(reader, writer, *await asyncio.open_connection(sock=mouth))
        except OSError:
            mouth.close()
        finally:
            relayed.discard(mark)

    config = _quic(False)
    config.load_cert_chain(identity)
    _, door = await loop.create_datagram_endpoint(
        lambda: _Door(configuration=config, stream_handler=lambda reader, writer: spawn(guest(reader, writer))), local_addr=("0.0.0.0", 0))

    async def answer(room, theirs):
        mine = ec.generate_private_key(ec.SECP256R1())
        cipher = _shared(mine, theirs, room)
        rooms[room] = cipher
        addresses = await door.addresses(near())
        point = _point(mine)
        board.put("zentap/1/" + room, {
            "c": _b64(certificate), "k": _b64(point), "e": _seal(cipher, addresses, b"host"),
            "s": _b64(key.sign(room.encode() + theirs + point, ec.ECDSA(hashes.SHA256()))),
        })
        await asyncio.sleep(20)
        rooms.pop(room, None)

    def heard(note):
        room = str(note["r"])[:32]
        if "e" in note:
            if cipher := rooms.pop(room, None):  # вторая копия с другой доски уже не нужна
                door.until = time.monotonic() + 15
                spawn(door.knock(_open(cipher, note["e"], b"guest")))
        elif room not in rooms:
            # shortcut: узнать адрес компьютера может любой, кто угадал его ID; войти без пароля и «Разрешить» — нет
            recent[:] = [at for at in recent if time.monotonic() - at < 60]
            if len(recent) < 20:
                recent.append(time.monotonic())
                theirs = base64.b64decode(note["k"])
                ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), theirs)
                rooms[room] = None
                spawn(answer(room, theirs))

    board = Board(topic_of(number), heard)
    try:
        await asyncio.Future()
    finally:
        board.close()
        door.close()
        for task in list(tasks):
            task.cancel()


class Road:
    """Дорога к компьютеру через интернет: пока открыта, он отвечает на 127.0.0.1:port."""

    def __init__(self, guest, server, fingerprint):
        self.guest, self.server, self.fingerprint = guest, server, fingerprint
        self.port = server.sockets[0].getsockname()[1]

    def close(self):
        self.server.close()
        self.guest.close()


async def reach(number, permanent_id, near=(), wait=15):
    """Находит компьютер по постоянному ID через интернет; Road или None."""
    loop = asyncio.get_running_loop()
    room, mine = secrets.token_hex(16), ec.generate_private_key(ec.SECP256R1())
    answered = loop.create_future()

    def heard(note):
        if answered.done():
            return
        certificate = base64.b64decode(note["c"])
        fingerprint = hashlib.sha256(certificate).hexdigest()
        if permanent_id(fingerprint) != number:
            return  # отозвался не тот компьютер
        point = base64.b64decode(note["k"])
        x509.load_der_x509_certificate(certificate).public_key().verify(base64.b64decode(note["s"]), room.encode() + _point(mine) + point, ec.ECDSA(hashes.SHA256()))
        cipher = _shared(mine, point, room)
        answered.set_result((cipher, _open(cipher, note["e"], b"host"), fingerprint))

    board = Board("zentap/1/" + room, heard)
    _, guest = await loop.create_datagram_endpoint(lambda: _Guest(QuicConnection(configuration=_quic(True))), local_addr=("0.0.0.0", 0))
    guest.peer = loop.create_future()
    opened = False
    try:
        async with asyncio.timeout(wait):
            looking = asyncio.create_task(guest.addresses(near))
            await board.ready.wait()
            while not answered.done():  # записку могли не услышать: доска подключилась позже
                board.put(topic_of(number), {"r": room, "k": _b64(_point(mine))})
                await asyncio.wait([answered], timeout=1.5)
            cipher, targets, fingerprint = answered.result()
            board.put(topic_of(number), {"r": room, "e": _seal(cipher, await looking, b"guest")})
            knocking = asyncio.create_task(guest.knock(targets, wait))
            peer = await guest.peer
            knocking.cancel()
            guest.connect(peer)
            await guest.wait_connected()

        async def carry(reader, writer):
            try:
                await _bridge(*await guest.create_stream(), reader, writer)
            except (OSError, RuntimeError):
                writer.close()

        server = await asyncio.start_server(carry, "127.0.0.1", 0)
        opened = True
        return Road(guest, server, fingerprint)
    except (TimeoutError, OSError):
        return None
    finally:
        board.close()
        if not opened:
            guest.close()


async def welcome_always(*args, **kwargs):
    """welcome, который не роняет приём подключений: связь через интернет — добавка к домашней."""
    while True:
        try:
            await welcome(*args, **kwargs)
        except Exception:
            traceback.print_exc()
        await asyncio.sleep(30)
