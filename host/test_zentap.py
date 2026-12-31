"""Запуск: python -m unittest. Мышь и клавиатура подменены, компьютер тест не трогает."""
import asyncio
import io
import struct
import json
import os
import re
import ssl
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from PIL import Image
from pynput.keyboard import Key
from pynput.mouse import Button
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed, InvalidStatus

import far
import viewer
import zentap

assert zentap.DEFAULTS["confirm"]  # в программе новое устройство без «Разрешить» не входит
# Остальные тесты — про связь, а не про разрешение (его проверяют тесты с confirm = True), поэтому здесь запрос выключен
zentap.DEFAULTS["confirm"] = zentap.access.settings["confirm"] = False


class FakeScreen:
    box = (0, 0, 1000, 500)

    on_audio = None

    def __init__(self, max_width):
        FakeScreen.last = self

    def grab(self):
        return Image.new("RGB", (100, 50), "red")

    def close(self):
        pass


class InputTest(unittest.TestCase):
    def setUp(self):
        self.mouse, self.keyboard = MagicMock(), MagicMock()
        self.mouse.position = (100, 100)
        self.input = zentap.Input((0, 0, 1000, 500), self.mouse, self.keyboard)

    def test_move_adds_up_and_stays_on_screen(self):
        self.input.handle({"t": "move", "dx": 0.1, "dy": 0.1})
        self.assertEqual(self.mouse.position, (200, 150))
        self.mouse.position = (100, 100)  # система ещё отдаёт старую позицию
        self.input.handle({"t": "move", "dx": 0.1, "dy": 0})
        self.assertEqual(self.mouse.position, (300, 150))
        self.input.handle({"t": "move", "dx": 9, "dy": -9})
        self.assertEqual(self.mouse.position, (999, 0))

    def test_small_scrolls_are_not_lost(self):
        for _ in range(4):
            self.input.handle({"t": "scroll", "dx": 0, "dy": zentap.SCROLL_STEP / 4})
        self.mouse.scroll.assert_called_once_with(0, 1)

    def test_touch_mode_moves_to_the_tapped_point(self):
        self.input.handle({"t": "pos", "x": 0.5, "y": 2})
        self.assertEqual(self.mouse.position, (500, 499))

    def test_id_and_password_proof(self):
        for address, number, shown in (
            ("192.168.1.37", 100293, "100 293"), ("192.168.255.255", 165535, "165 535"),
            ("10.0.0.5", 10000005, "1000 0005"), ("10.255.255.255", 26777215, "2677 7215"),
            ("172.16.0.1", 30000001, "3000 0001"), ("172.31.255.255", 31048575, "3104 8575"),
            ("127.0.0.1", 2130706433, "2 130 706 433"), ("100.64.0.1", 1681915905, "1 681 915 905"),
        ):
            self.assertEqual(zentap.computer_id(address), number)
            self.assertEqual(zentap.show_id(number), shown)
            self.assertEqual(zentap.id_address(shown), address)
        # Эталон PBKDF2: приложение на iPhone обязано получить то же значение
        self.assertEqual(zentap.proof("ABCD2345", "ab" * 32), "a36356c585c5a5034dd643be1dd6fd2908faf0be7560a87582083910d17bffc5")
        self.assertNotEqual(zentap.proof("ABCD2345", "ab" * 32), zentap.proof("ABCD2345", "cd" * 32))

    def test_keys_and_text(self):
        self.input.handle({"t": "key", "k": "copy"})
        self.keyboard.pressed.assert_called_once_with(Key.cmd if zentap.MAC else Key.ctrl)
        self.keyboard.tap.assert_called_once_with(zentap._letter("c"))
        self.input.handle({"t": "text", "s": "Привет"})
        self.keyboard.type.assert_called_once_with("Привет")
        with self.assertRaises(KeyError):
            self.input.handle({"t": "key", "k": "нет такой"})

    def test_every_phone_button_is_known_to_the_computer(self):
        swift = (Path(__file__).parent.parent / "ios/Sources/ZenTapApp.swift").read_text()
        buttons = set(re.findall(r'name: "(\w+)"', swift))
        self.assertGreater(len(buttons), 15)
        self.assertLessEqual(buttons | set(viewer.SPECIAL_KEYS.values()) | set(viewer.SHORTCUTS.values()), set(zentap.KEYS))

    @unittest.skipUnless(zentap.MAC, "коды клавиш macOS")
    def test_mac_buttons_send_the_right_keys(self):
        import Quartz
        from pynput.keyboard import Controller

        command = Quartz.kCGEventFlagMaskCommand
        expected = {  # кнопка: (код клавиши macOS, нужен ли ⌘)
            "enter": (0x24, 0), "backspace": (0x33, 0), "tab": (0x30, 0), "esc": (0x35, 0),
            "up": (0x7E, 0), "down": (0x7D, 0), "left": (0x7B, 0), "right": (0x7C, 0),
            "copy": (8, command), "paste": (9, command), "cut": (7, command), "undo": (6, command),
            "all": (0, command), "search": (0x31, command),
        }
        mapping = Controller()._mapping
        for name, (code, flag) in expected.items():
            *modifiers, key = zentap.KEYS[name]
            event = getattr(key, "value", key)._event(set(modifiers), mapping, True)
            self.assertEqual(Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode), code, name)
            self.assertEqual(Quartz.CGEventGetFlags(event) & command, flag, name)

    @unittest.skipUnless(zentap.MAC, "Mission Control есть только на Mac")
    def test_windows_button_opens_mission_control(self):
        with patch.object(zentap.subprocess, "Popen") as popen:
            self.input.handle({"t": "key", "k": "windows"})
        popen.assert_called_once_with(["open", "-a", "Mission Control"])
        self.keyboard.tap.assert_not_called()


class PasswordTest(unittest.TestCase):
    def test_easy_by_default_and_strong_on_request(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder) / "p"
            easy = zentap.credentials(folder)[3]
            self.assertRegex(easy, r"^\d{4}$")
            self.assertEqual(zentap.show_password("0123"), "0123")
            self.assertEqual(zentap.show_password("012345"), "012 345")
            strong = zentap.new_password(folder, strong=True)
            self.assertRegex(strong, r"^\d{6}$")
            self.assertEqual(zentap.credentials(folder)[3], strong)  # новый пароль действует после перезапуска приёма
            self.assertEqual(zentap.show_password("ABCD2345"), "ABCD-2345")  # пароли прежних версий

    def test_entry_locks_after_five_wrong_attempts(self):
        now = [0]
        check = zentap.check_token("right", clock=lambda: now[0])
        def attempt(token, address="192.168.1.7"):
            connection, request = MagicMock(), MagicMock()
            connection.respond = lambda status, text: status
            connection.remote_address = (address, 5000)
            request.headers = {"Authorization": f"Bearer {token}"}
            return check(connection, request)

        self.assertEqual([attempt("wrong") for _ in range(4)], [401] * 4)
        self.assertIsNone(attempt("right"))  # верный вход обнуляет счёт
        self.assertEqual([attempt("wrong") for _ in range(5)], [401] * 5)
        self.assertEqual(attempt("right"), 429)  # закрыто даже для верного пароля
        self.assertIsNone(attempt("right", "192.168.1.8"))  # но только тому адресу, с которого ошибались
        now[0] = 301
        self.assertEqual([attempt("wrong") for _ in range(5)], [401] * 5)
        now[0] = 301 + 599
        self.assertEqual(attempt("right"), 429)  # вторая блокировка вдвое дольше
        now[0] = 301 + 601
        self.assertIsNone(attempt("right"))


class AccessTest(unittest.IsolatedAsyncioTestCase):
    async def test_new_device_waits_for_the_owner(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            zentap.save_json(folder / "settings.json", {"confirm": True})
            asked = []
            access = zentap.Access(folder, lambda request, name: asked.append((request, name)))
            owner, guest = AsyncMock(), AsyncMock()
            access.devices["owner-phone"] = "iPhone"
            self.assertTrue(await access.allowed(owner, "owner-phone", "iPhone"))  # знакомое входит без вопросов
            access.connected.add(owner)

            entering = asyncio.create_task(access.allowed(guest, "new-laptop", "Ноутбук"))
            await asyncio.sleep(0.01)
            guest.send.assert_awaited_once_with('"wait"')
            request = asked[0][0]
            self.assertEqual(json.loads(owner.send.await_args.args[0]), {"ask": request, "name": "Ноутбук"})  # вопрос пришёл и на телефон хозяина
            access.answer(request, True)
            self.assertTrue(await entering)
            self.assertEqual(zentap.Access(folder).devices["new-laptop"], "Ноутбук")  # запомнено и после перезапуска

            entering = asyncio.create_task(access.allowed(guest, "stranger", "Чужой"))
            await asyncio.sleep(0.01)
            access.answer(asked[1][0], False)
            self.assertFalse(await entering)
            self.assertFalse(await access.allowed(guest, "silent", "Молчун", wait=0.01))  # никто не ответил
            self.assertFalse(await access.allowed(guest, "", "Старая версия"))
            self.assertNotIn("stranger", access.devices)

    def test_own_password_and_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertEqual(zentap.set_password(folder, "12 34 56"), "123456")
            self.assertEqual(zentap.credentials(folder)[3], "123456")
            for wrong in ("123", "123456789", "12ab", ""):
                with self.assertRaises(ValueError):
                    zentap.set_password(folder, wrong)
            self.assertEqual(zentap.Access(folder).settings, zentap.DEFAULTS)
            self.assertEqual(zentap.device_id(folder), zentap.device_id(folder))


class AddressTest(unittest.TestCase):
    def test_home_network_wins_over_vpn(self):
        self.assertEqual(zentap.pick_address(["198.18.0.1", "127.0.0.1", "192.168.1.253"]), "192.168.1.253")
        self.assertEqual(zentap.pick_address(["10.0.0.5", "192.168.1.2"]), "10.0.0.5")
        self.assertEqual(zentap.pick_address(["8.8.8.8", "169.254.1.1"]), "8.8.8.8")


    def test_neighbours_are_searched_only_at_home(self):
        hosts = zentap.neighbours(["192.168.31.90", "192.168.31.90", "8.8.8.8", "127.0.0.1"])
        self.assertEqual((len(hosts), hosts[0], hosts[-1]), (254, "192.168.31.1", "192.168.31.254"))

    def test_no_network_is_not_an_error(self):
        with patch.object(zentap.socket, "socket", side_effect=OSError), patch.object(zentap.subprocess, "run", side_effect=OSError), patch.object(zentap.socket, "gethostbyname_ex", side_effect=OSError):
            self.assertEqual(zentap.lan_address(), "127.0.0.1")

    def test_new_id_replaces_the_old_one(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            first = zentap.permanent_id(zentap.credentials(folder)[2])
            self.assertEqual(first, zentap.permanent_id(zentap.credentials(folder)[2]))  # между запусками не меняется
            self.assertNotEqual(first, zentap.new_id(folder))
            self.assertRegex(zentap.show_id(first), r"^\d{3} \d{3} \d{3}$")


class FramesTest(unittest.TestCase):
    def test_light_while_moving_and_sharp_when_still(self):
        from PIL import ImageDraw
        blank, moved = Image.new("RGB", (2560, 1600), "white"), Image.new("RGB", (2560, 1600), "black")
        typed = moved.copy()
        ImageDraw.Draw(typed).rectangle((100, 100, 140, 140), fill="white")
        grabs = iter([blank, moved, None, None, None, typed])
        frames, clock = zentap.Frames(MagicMock(grab=lambda: next(grabs)), 92, patches=True), [100.0]
        width = lambda data: Image.open(io.BytesIO(data)).width
        with patch.object(zentap.time, "monotonic", lambda: clock[0]):
            self.assertEqual([width(frames.next()), width(frames.next())], [1280, 1280])  # движение — лёгкие кадры
            self.assertIsNone(frames.next())
            clock[0] += 0.3
            self.assertEqual(width(frames.next()), 2560)  # замерло — чёткий, один раз
            self.assertIsNone(frames.next())
            patch_ = frames.next()  # изменилась буква — идёт только её кусочек, на своё место
            self.assertEqual((patch_[:1], struct.unpack(">4H", patch_[1:9])), (zentap.PATCH, (98, 98, 46, 46)))
            self.assertEqual(Image.open(io.BytesIO(patch_[9:])).size, (46, 46))
            old = zentap.Frames(MagicMock(grab=iter([moved, typed]).__next__), 92)
            old.next()
            self.assertEqual(width(old.next()), 2560)  # прежние версии получают целый кадр


class ViewerTest(unittest.TestCase):
    def test_id_to_address(self):
        self.assertEqual(viewer.address_of("3 232 235 813"), "192.168.1.37")  # ID прежних версий
        # адрес в интернете короче 9 цифр нельзя спутать с домашним: ID сдвинут и читается обратно
        for address in ("5.1.2.3", "1.2.3.4", "84.54.1.1", "192.168.1.37", "10.1.2.3", "172.20.0.9", "100.101.102.103"):
            self.assertEqual(viewer.address_of(zentap.show_id(zentap.computer_id(address))), address)
        self.assertEqual(len(str(zentap.computer_id("5.1.2.3"))), 10)
        self.assertEqual(viewer.address_of(zentap.show_id(zentap.computer_id("58.1.2.3"))), "58.1.2.3")
        self.assertEqual(len(str(zentap.computer_id("58.1.2.3"))), 10)  # 9 цифр — только постоянный ID
        for wrong in ("", "abc", "123", "999 999", "9999 9999", "123 456 789", "99999999999", "5 294 967 296"):
            with self.assertRaises(ValueError):
                viewer.address_of(wrong)

    def test_keys_become_commands(self):
        command = viewer.key_command
        self.assertEqual(command("Return", "\r", 0, 0), {"t": "key", "k": "enter"})
        self.assertEqual(command("Cyrillic_pe", "п", 0, 0), {"t": "text", "s": "п"})
        self.assertEqual(command("c", "c", 0x8, 0, mac=True), {"t": "key", "k": "copy"})
        self.assertEqual(command("Cyrillic_em", "м", 0x4, 86, mac=False), {"t": "key", "k": "paste"})
        self.assertEqual(command("??", "", 0x4, 86, mac=False), {"t": "key", "k": "paste"})
        self.assertIsNone(command("q", "q", 0x8, 0, mac=True))  # ⌘Q не должен закрыть программу на том компьютере
        self.assertIsNone(command("Shift_L", "", 0, 0))

    def test_session_controls_a_real_server(self):
        import threading
        import time

        mouse = MagicMock()
        mouse.position = (500, 250)
        board = MagicMock()
        started, stop = threading.Event(), threading.Event()
        state = {}

        async def serve_until_stopped(folder):
            token, tls, _, state["password"] = zentap.credentials(Path(folder) / "p")
            async with serve(zentap.client, "127.0.0.1", 0, ssl=tls, process_request=zentap.check_token(token)) as server:
                state["port"] = server.sockets[0].getsockname()[1]
                started.set()
                while not stop.is_set():
                    await asyncio.sleep(0.05)

        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(zentap, "Screen", FakeScreen),
            patch.object(zentap, "Mouse", lambda: mouse),
            patch.object(zentap, "Keyboard", MagicMock()),
            patch.object(zentap, "input_allowed", lambda: True),
            patch.object(zentap, "SAVE", Path(folder) / "saved"),
            patch.object(zentap, "access", zentap.Access()),
            patch.object(zentap, "clipboard", board),
        ):
            server = threading.Thread(target=lambda: asyncio.run(serve_until_stopped(folder)), daemon=True)
            server.start()
            self.assertTrue(started.wait(5))
            with patch.object(zentap, "PORT", state["port"]):
                wrong = viewer.Session("2 130 706 433", "0000" if state["password"] != "0000" else "1111", folder=Path(folder))
                wrong.start()
                wrong.join(10)
                self.assertEqual(wrong.error, "Неверный пароль.")

                # сохранённый ключ уходит только компьютеру с тем же отпечатком
                stolen = viewer.Session("2130706433", token="saved-key", folder=Path(folder), fingerprint="0" * 64)
                stolen.start()
                stolen.join(10)
                self.assertIn("другой компьютер", stolen.error)

                # по постоянному ID компьютер находится в сети сам; чужой номер — нет
                number = zentap.permanent_id(zentap.credentials(Path(folder) / "p")[2])
                self.assertEqual(asyncio.run(zentap.find(number, ["127.0.0.1"])), "127.0.0.1")
                self.assertIsNone(asyncio.run(zentap.find(number + 1, ["127.0.0.1"])))
                with patch.object(zentap, "neighbours", lambda own: ["127.0.0.1"]):
                    round_trip = viewer.Session(zentap.show_id(number), state["password"], folder=Path(folder))
                    round_trip.start()
                    round_trip.join(10)
                self.assertIn("этого же компьютера", round_trip.error)  # нашёлся, но это он сам

                session = viewer.Session("2130706433", state["password"], folder=Path(folder))
                session.start()
                deadline = time.time() + 10
                while not session.frame and time.time() < deadline:
                    time.sleep(0.05)
                self.assertTrue(session.frame.startswith(b"\xff\xd8"), session.error)
                self.assertEqual(session.number, number)  # вошли по адресу — запомнится постоянный ID
                # файл на тот компьютер и обратно, текст в буфер
                source = Path(folder) / "туда.bin"
                source.write_bytes(bytes(range(256)) * 1000)
                session.upload(source)
                deadline = time.time() + 5
                while "сохранён на том" not in session.note and time.time() < deadline:
                    time.sleep(0.05)
                self.assertEqual((Path(folder) / "saved" / "туда.bin").read_bytes(), source.read_bytes())
                zentap.access.copied = [str(source)]
                session.send({"t": "fetch"})
                deadline = time.time() + 5
                while "(2).bin» сохранён" not in session.note and time.time() < deadline:
                    time.sleep(0.05)
                self.assertEqual((Path(folder) / "saved" / "туда (2).bin").read_bytes(), source.read_bytes())
                session.send({"t": "key", "k": "клавиша-из-будущей-версии"})  # непонятная команда связь не рвёт
                session.send({"t": "clip", "s": "текст"})
                session.send({"t": "pos", "x": 0.1, "y": 0.5})
                session.send({"t": "down"})
                time.sleep(0.3)
                self.assertEqual(mouse.position, (100, 250))
                mouse.press.assert_called_once_with(Button.left)
                board.write.assert_called_once_with("текст")
                session.close()
                session.join(5)
                self.assertFalse(session.is_alive())
            stop.set()
            server.join(5)


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def test_token_frames_and_release_on_disconnect(self):
        mouse = MagicMock()
        mouse.position = (500, 250)
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(zentap, "Screen", FakeScreen),
            patch.object(zentap, "Mouse", lambda: mouse),
            patch.object(zentap, "Keyboard", MagicMock()),
            patch.object(zentap, "input_allowed", lambda: False),
        ):
            guests = []
            zentap.access.on_guests = guests.append
            token, tls, fingerprint, password = zentap.credentials(Path(folder) / "p")
            self.assertEqual(token, zentap.credentials(Path(folder) / "p")[0])
            self.assertEqual(token, zentap.proof(password, fingerprint))
            self.assertRegex(password, r"^\d{4}$")
            trust_any = ssl._create_unverified_context()
            async with serve(zentap.client, "127.0.0.1", 0, ssl=tls, process_request=zentap.check_token(token)) as server:
                url = f"wss://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                for headers in ({}, {"Authorization": "Bearer wrong"}):
                    with self.assertRaises(InvalidStatus) as refused:
                        await connect(url, ssl=trust_any, additional_headers=headers)
                    self.assertEqual(refused.exception.response.status_code, 401)

                async with connect(url, ssl=trust_any, additional_headers={"Authorization": f"Bearer {token}"}) as ws:
                    self.assertEqual(await ws.recv(), '"no-input"')  # телефон узнаёт, что нажатия не сработают
                    self.assertEqual(json.loads(await ws.recv()), [0.5, 0.5])
                    self.assertTrue((await ws.recv()).startswith(b"\xff\xd8"))
                    with self.assertRaises(TimeoutError):  # без "ready" второго кадра нет
                        await asyncio.wait_for(ws.recv(), 0.3)
                    await ws.send('{"t":"ready"}')
                    self.assertIsInstance(await asyncio.wait_for(ws.recv(), 2), bytes)
                    await ws.send('{"t":"down"}')
                await asyncio.sleep(0.2)
            self.assertEqual([[g["address"] for g in seen] for seen in guests], [["127.0.0.1"], []])  # окно узнаёт, кто подключён и когда он ушёл
            mouse.press.assert_called_once_with(Button.left)
            mouse.release.assert_called_once_with(Button.left)

    async def test_view_only_ignores_input_and_denied_device_is_closed(self):
        mouse = MagicMock()
        mouse.position = (500, 250)
        access = zentap.Access()
        access.settings["view_only"] = True
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(zentap, "Screen", FakeScreen),
            patch.object(zentap, "Mouse", lambda: mouse),
            patch.object(zentap, "Keyboard", MagicMock()),
            patch.object(zentap, "access", access),
        ):
            token, tls, _, _ = zentap.credentials(Path(folder) / "p")
            trust_any = ssl._create_unverified_context()
            async with serve(zentap.client, "127.0.0.1", 0, ssl=tls, process_request=zentap.check_token(token)) as server:
                url = f"wss://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                headers = {"Authorization": f"Bearer {token}", "X-Device": "known", "X-Name": "%D0%9C%D0%BE%D0%B9"}
                async with connect(url, ssl=trust_any, additional_headers=headers) as ws:
                    self.assertEqual(await ws.recv(), '"view-only"')
                    await ws.send('{"t":"down"}')
                    await ws.send('{"t":"text","s":"x"}')
                    await asyncio.sleep(0.2)
                mouse.press.assert_not_called()
                self.assertEqual(access.devices, {"known": "Мой"})

                access.settings["confirm"] = True
                async with connect(url, ssl=trust_any, additional_headers={**headers, "X-Device": "new"}) as ws:
                    self.assertEqual(await ws.recv(), '"wait"')
                    access.answer(next(iter(access.pending)), False)
                    with self.assertRaises(ConnectionClosed) as closed:
                        await ws.recv()
                    self.assertEqual(closed.exception.rcvd.code, 4003)

    async def test_files_and_clipboard_travel_both_ways(self):
        mouse = MagicMock()
        mouse.position = (500, 250)
        access, board = zentap.Access(), MagicMock()
        board.state.return_value = 1
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(zentap, "Screen", FakeScreen),
            patch.object(zentap, "Mouse", lambda: mouse),
            patch.object(zentap, "Keyboard", MagicMock()),
            patch.object(zentap, "access", access),
            patch.object(zentap, "clipboard", board),
            patch.object(zentap, "SAVE", Path(folder) / "in"),
        ):
            token, tls, _, _ = zentap.credentials(Path(folder) / "p")
            copied = Path(folder) / "отчёт.txt"
            copied.write_bytes(b"x" * (zentap.CHUNK + 5))
            (Path(folder) / "in").mkdir()
            (Path(folder) / "in" / "a.txt").write_text("старый")
            async with serve(zentap.client, "127.0.0.1", 0, ssl=tls, process_request=zentap.check_token(token), max_size=512 * 1024) as server:
                url = f"wss://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                async with connect(url, ssl=ssl._create_unverified_context(), additional_headers={"Authorization": f"Bearer {token}"}, max_size=None) as ws:
                    async def texts(count):  # кадры и положение курсора пропускаем
                        found = []
                        while len(found) < count:
                            message = await asyncio.wait_for(ws.recv(), 3)
                            if isinstance(message, bytes):
                                await ws.send('{"t":"ready"}')
                            elif message.startswith("{"):
                                found.append(json.loads(message))
                        return found

                    # с устройства на компьютер: текст и файл с чужим путём в имени
                    await ws.send(json.dumps({"t": "clip", "s": "привет"}))
                    await ws.send(json.dumps({"t": "file", "name": "../../a.txt", "size": 5}))
                    await ws.send(json.dumps({"t": "data", "d": "aGVs"}))
                    await ws.send(json.dumps({"t": "data", "d": "bG8="}))
                    self.assertEqual(await texts(1), [{"saved": "a (2).txt"}])
                    board.write.assert_called_once_with("привет")
                    self.assertEqual((Path(folder) / "in" / "a (2).txt").read_bytes(), b"hello")
                    self.assertEqual((Path(folder) / "in" / "a.txt").read_text(), "старый")  # прежний файл цел
                    self.assertEqual(list(Path(folder).glob("*/*.part")), [])

                    # с компьютера на устройство: скопированный текст, затем скопированный файл
                    board.state.return_value, board.files.return_value, board.text.return_value = 2, [], "с компьютера"
                    sharing = asyncio.create_task(zentap.share_clipboard(0.05))
                    self.assertEqual(await texts(2), [{"files": []}, {"clip": "с компьютера"}])
                    board.state.return_value, board.files.return_value = 3, [str(copied)]
                    self.assertEqual(await texts(1), [{"files": ["отчёт.txt"]}])
                    sharing.cancel()
                    await ws.send('{"t":"fetch"}')
                    head, first, second = await texts(3)
                    self.assertEqual(head, {"file": {"name": "отчёт.txt", "size": zentap.CHUNK + 5}})
                    self.assertEqual(len(zentap.base64.b64decode(first["data"])) + len(zentap.base64.b64decode(second["data"])), zentap.CHUNK + 5)

                    # звук: идёт только после просьбы и перестаёт после отказа
                    await ws.send('{"t":"audio","on":true}')
                    while not FakeScreen.last.on_audio:
                        await asyncio.sleep(0.01)
                    FakeScreen.last.on_audio(b"sound")
                    heard = b""
                    while not heard.startswith(zentap.SOUND):
                        heard = await asyncio.wait_for(ws.recv(), 3)
                        if isinstance(heard, str):
                            heard = b""
                        elif not heard.startswith(zentap.SOUND):
                            await ws.send('{"t":"ready"}')
                    self.assertEqual(heard, zentap.SOUND + b"sound")
                    await ws.send('{"t":"audio","on":false}')
                    while FakeScreen.last.on_audio:
                        await asyncio.sleep(0.01)

                    await ws.send(json.dumps({"t": "file", "name": "обрыв.bin", "size": 100}))
                    await ws.send(json.dumps({"t": "data", "d": "AAAA"}))
                await asyncio.sleep(0.2)
            self.assertEqual(sorted(p.name for p in (Path(folder) / "in").iterdir()), ["a (2).txt", "a.txt"])  # недокачанный файл убран


class NoticeTest(unittest.IsolatedAsyncioTestCase):
    async def test_warning_clears_when_permission_is_given(self):
        answers, sent = iter([False, False, True]), []

        class Socket:
            async def send(self, message):
                sent.append(message)

        with patch.object(zentap, "input_allowed", lambda: next(answers)):
            await zentap._tell_when_allowed(Socket(), 0)
        self.assertEqual(sent, ['"input-ok"'])


class OwnerTest(unittest.IsolatedAsyncioTestCase):
    async def test_owner_wins_and_can_chat_kick_and_forbid(self):
        mouse = MagicMock()
        mouse.position = (500, 250)
        access, owner, chat = zentap.Access(), zentap.Owner(), []
        access.on_chat = lambda name, text: chat.append((name, text))
        with (
            patch.object(zentap, "Screen", FakeScreen),
            patch.object(zentap, "Mouse", lambda: mouse),
            patch.object(zentap, "Keyboard", MagicMock()),
            patch.object(zentap, "input_allowed", lambda: True),
            patch.object(zentap, "access", access),
            patch.object(zentap, "owner", owner),
        ):
            async with serve(zentap.client, "127.0.0.1", 0) as server:
                url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
                headers = {"X-Device": "phone-1", "X-Name": "iPhone"}
                async with connect(url, additional_headers=headers) as ws:
                    async def until(wanted):
                        while (message := await asyncio.wait_for(ws.recv(), 2)) != wanted:
                            pass

                    owner.touched(10, 10, True)  # движение, посланное программой, хозяином не считается
                    self.assertFalse(owner.active)
                    owner.touched(10, 10, False)  # а это — сам хозяин
                    await ws.send('{"t":"ready"}')
                    await until('"owner"')
                    await ws.send('{"t":"down"}')
                    await ws.send('{"t":"chat","s":" привет "}')
                    await asyncio.sleep(0.2)
                    mouse.press.assert_not_called()  # пока хозяин работает сам, чужое нажатие не выполняется
                    self.assertEqual(chat, [("iPhone", "привет")])
                    owner.last = 0  # хозяин отпустил мышь
                    await ws.send('{"t":"ready"}')
                    await until('"free"')
                    await ws.send('{"t":"down"}')
                    await asyncio.sleep(0.2)
                    mouse.press.assert_called_once_with(Button.left)
                    await access.tell({"chat": "hello"})
                    await until('{"chat": "hello"}')
                    access.kick("phone-1", forbid=True)  # хозяин отключает и закрывает вход
                    with self.assertRaises(ConnectionClosed) as closed:
                        while True:
                            await asyncio.wait_for(ws.recv(), 2)
                    self.assertEqual(closed.exception.rcvd.code, 4003)
                async with connect(url, additional_headers=headers) as ws:
                    with self.assertRaises(ConnectionClosed) as closed:
                        await asyncio.wait_for(ws.recv(), 2)
                    self.assertEqual(closed.exception.rcvd.code, 4003)  # и обратно его уже не пускают


class LoopTest(unittest.TestCase):
    def test_connecting_to_itself_or_back_to_its_controller_is_refused(self):
        with patch.object(zentap, "lan_address", lambda: "192.168.1.5"):
            self.assertIn("этого же компьютера", viewer.impossible("192.168.1.5", []))
            self.assertIn("этого же компьютера", viewer.impossible("127.0.0.1", []))
            self.assertIn("по кругу", viewer.impossible("192.168.1.9", ["192.168.1.9"]))
            self.assertIsNone(viewer.impossible("192.168.1.9", ["192.168.1.7"]))
        self.assertIn("этого же компьютера", viewer.impossible("84.54.1.1", [], ["192.168.1.5", "84.54.1.1"]))  # свои адреса без запроса сети


class UpdateTest(unittest.TestCase):
    def test_only_a_newer_release_from_our_repository_is_offered(self):
        import update

        def release(tag, link):
            return json.dumps({"tag_name": tag, "body": "Что нового", "html_url": update.HOME + "releases", "assets": [{"name": update.FILE, "browser_download_url": link}]}).encode()

        good = update.HOME + "releases/download/v9.10.0/" + update.FILE
        for answer, expected in (
            (release("v9.10.0", good), ("9.10.0", good, "Что нового", 0, "")),  # 9.10 новее 9.9: сравниваем числа, а не буквы
            (release("v" + update.VERSION, good), None),
            (release("v0.9.0", good), None),
            (release("v9.10.0", "https://example.com/ZenTap.dmg"), None),  # чужую ссылку не открываем
            (b"not json", None),
        ):
            with patch.object(update, "_fetch", lambda: answer):
                self.assertEqual(update.check(), expected)
        self.assertGreater(update.numbers("v9.10.0"), update.numbers("9.9.9"))


class InstallNowTest(unittest.TestCase):
    def test_updates_itself_only_when_nobody_is_disturbed(self):
        import update

        release = ("9.9.9", "https://example.com", "", 1)
        with patch.object(update, "automatic", return_value=True):
            self.assertTrue(update.install_now(release, [], False, False))
            self.assertFalse(update.install_now(release, [{"name": "iPhone"}], False, False))  # кто-то управляет компьютером
            self.assertFalse(update.install_now(release, [], True, False))  # сами управляем другим компьютером
            self.assertFalse(update.install_now(release, [], False, True))  # уже пробовали и не вышло
            self.assertFalse(update.install_now(None, [], False, False))
        with patch.object(update, "automatic", return_value=False):
            self.assertFalse(update.install_now(release, [], False, False))  # эту сборку сама заменить не может


class UpdateEnvironmentTest(unittest.TestCase):
    def test_new_version_does_not_inherit_the_old_program_folder(self):
        import update
        with patch.dict(os.environ, {"_PYI_APPLICATION_HOME_DIR": "gone", "_PYI_ARCHIVE_FILE": "ZenTap.exe", "_MEIPASS2": "gone", "KEEP": "1"}):
            fresh = update.fresh_environment()
        self.assertEqual([name for name in fresh if name.startswith(("_PYI_", "_MEIPASS"))], [])
        self.assertEqual((fresh["KEEP"], fresh["PYINSTALLER_RESET_ENVIRONMENT"]), ("1", "1"))


class InternetTest(unittest.IsolatedAsyncioTestCase):
    def test_tailscale_address_counts_as_internet(self):
        self.assertEqual(zentap.id_address(str(zentap.computer_id("100.101.102.103"))), "100.101.102.103")
        self.assertTrue(zentap.from_internet("100.101.102.103") and zentap.from_internet("8.8.8.8"))
        self.assertFalse(zentap.from_internet("192.168.1.5") or zentap.from_internet("127.0.0.1"))

    async def test_stranger_from_internet_waits_for_owner_even_without_confirm(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            zentap.save_json(folder / "settings.json", {"confirm": False})
            access = zentap.Access(folder)
            home, far = AsyncMock(), AsyncMock()
            home.remote_address, far.remote_address = ("192.168.1.9", 1), ("100.101.102.103", 1)
            self.assertTrue(await access.allowed(home, "home-phone", "iPhone"))
            self.assertFalse(await access.allowed(far, "far-phone", "Чужой", wait=0.01))  # никто не разрешил
            self.assertTrue(await access.allowed(far, "home-phone", "iPhone"))  # знакомое входит и из интернета


class FarLockTest(unittest.TestCase):
    def test_strangers_from_internet_do_not_lock_out_known_device(self):
        def enter(port, token, device):
            connection = MagicMock(remote_address=("127.0.0.1", port))
            connection.respond = lambda status, text: status
            return check(connection, MagicMock(headers={"Authorization": f"Bearer {token}", "X-Device": device}))

        check = zentap.check_token("верный")
        with patch.object(zentap, "RELAYED", {1, 2}), patch.object(zentap.access, "devices", {"свой": "iPhone"}):
            for _ in range(5):
                self.assertEqual(enter(1, "мимо", "чужой"), 401)
            self.assertEqual(enter(1, "верный", "чужой"), 429)
            self.assertIsNone(enter(2, "верный", "свой"))


class FarTest(unittest.IsolatedAsyncioTestCase):
    async def board(self, reader, writer):
        """Маленькая доска вместо настоящей: подписка и рассылка."""
        self.clients.append([writer, b""])
        me = self.clients[-1]
        try:
            while True:
                kind, body = await far.Board._read(reader)
                if kind == 0x82:
                    me[1] = body[4:-1]
                    writer.write(b"\x90\x03" + body[:2] + b"\0")
                elif kind == 0x30:
                    size = struct.unpack(">H", body[:2])[0]
                    self.notes.append(body)
                    for other, topic in self.clients:
                        if topic == body[2:2 + size]:
                            other.write(far._packet(0x30, body))
        except (EOFError, OSError):
            pass

    async def test_computer_is_reached_by_id_and_notes_are_sealed(self):
        self.clients, self.notes, seen, relayed = [], [], [], set()
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            _, tls, fingerprint, _ = zentap.credentials(folder)
            number = zentap.permanent_id(fingerprint)

            async def computer(reader, writer):  # вместо приёма подключений: отвечает тем же
                seen.append(writer.get_extra_info("peername")[1] in relayed)
                while data := await reader.read(65536):
                    writer.write(data)
                    await writer.drain()

            local = await asyncio.start_server(computer, "127.0.0.1", 0)
            board = await asyncio.start_server(self.board, "127.0.0.1", 0, ssl=tls)
            with patch.object(far, "BOARDS", [("127.0.0.1", board.sockets[0].getsockname()[1])]), patch.object(far, "STUN", []), patch.object(far._Knocker, "PATIENCE", 0.1):
                host = asyncio.create_task(far.welcome(folder / "identity.pem", number, local.sockets[0].getsockname()[1], relayed, lambda: ["127.0.0.1"]))
                await asyncio.sleep(0.3)
                road = await far.reach(number, zentap.permanent_id)
                self.assertEqual(road.fingerprint, fingerprint)
                reader, writer = await asyncio.open_connection("127.0.0.1", road.port)
                blob = bytes(range(256)) * 4096
                writer.write(blob)
                self.assertEqual(await asyncio.wait_for(reader.readexactly(len(blob)), 20), blob)
                self.assertEqual(seen, [True])  # приём знает, что гость из интернета
                writer.close()
                road.close()
                self.assertFalse(any(b"127.0.0.1" in note for note in self.notes))  # адресов на доске не видно
                self.assertIsNone(await far.reach(number, lambda fingerprint: 0, wait=1))  # отозвался не тот — не соединяемся
                host.cancel()
            local.close()
            board.close()


if __name__ == "__main__":
    unittest.main()
